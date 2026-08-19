package knowledgedocument

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"sync/atomic"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

// ReconcilerConfig controls the Go-owned polling loop. It deliberately keeps
// scheduling concerns out of the RAG execution contract.
type ReconcilerConfig struct {
	Interval    time.Duration
	BatchSize   int
	Timeout     time.Duration
	Backoff     time.Duration
	Concurrency int
}

// Reconciler polls the product projection and asks Service to either submit a
// pending document or refresh a queued/running execution. A durable claim
// prevents two API processes from acting on the same document concurrently.
type Reconciler struct {
	service *Service
	store   ReconciliationStore
	cfg     ReconcilerConfig
	logger  *slog.Logger
	now     func() time.Time

	sequence atomic.Uint64
	done     chan struct{}
	once     sync.Once
}

func NewReconciler(
	service *Service,
	store ReconciliationStore,
	cfg ReconcilerConfig,
	loggers ...*slog.Logger,
) (*Reconciler, error) {
	if service == nil {
		return nil, errors.New("knowledge document reconciler service is required")
	}
	if store == nil {
		return nil, errors.New("knowledge document reconciler store is required")
	}
	if cfg.Interval <= 0 {
		return nil, errors.New("knowledge document reconciler interval must be greater than zero")
	}
	if cfg.BatchSize <= 0 {
		return nil, errors.New("knowledge document reconciler batch size must be greater than zero")
	}
	if cfg.Timeout <= 0 {
		return nil, errors.New("knowledge document reconciler timeout must be greater than zero")
	}
	if cfg.Backoff < 0 {
		return nil, errors.New("knowledge document reconciler backoff must not be negative")
	}
	if cfg.Concurrency <= 0 {
		return nil, errors.New("knowledge document reconciler concurrency must be greater than zero")
	}
	var logger *slog.Logger
	if len(loggers) > 0 {
		logger = loggers[0]
	}
	return &Reconciler{
		service: service,
		store:   store,
		cfg:     cfg,
		logger:  logger,
		now:     time.Now,
		done:    make(chan struct{}),
	}, nil
}

// RunOnce is the explicit trigger seam for tests and operational recovery.
// It always limits the database query to cfg.BatchSize and waits for all
// claimed work in this batch before returning.
func (r *Reconciler) RunOnce(ctx context.Context) error {
	if ctx == nil {
		ctx = context.Background()
	}
	now := r.now().UTC()
	candidates, err := r.store.ListReconciliationCandidates(ctx, now, r.cfg.BatchSize)
	if err != nil {
		return fmt.Errorf("list reconciliation candidates: %w", err)
	}

	sem := make(chan struct{}, r.cfg.Concurrency)
	var wait sync.WaitGroup
	var mu sync.Mutex
	var runErrors []error
	appendError := func(value error) {
		if value == nil {
			return
		}
		mu.Lock()
		runErrors = append(runErrors, value)
		mu.Unlock()
	}
	for _, candidate := range candidates {
		if ctx.Err() != nil {
			break
		}
		token := r.claimToken(candidate.DocumentID)
		claimUntil := now.Add(r.leaseDuration())
		claimed, claimErr := r.store.ClaimReconciliation(ctx, candidate.DocumentID, token, now, claimUntil)
		if claimErr != nil {
			appendError(fmt.Errorf("claim document %s: %w", candidate.DocumentID, claimErr))
			continue
		}
		if !claimed {
			continue
		}

		select {
		case sem <- struct{}{}:
		case <-ctx.Done():
			_ = r.release(ctx, candidate.DocumentID, token, r.now().UTC().Add(r.retryDelay(false)))
			break
		}
		if ctx.Err() != nil {
			break
		}
		wait.Add(1)
		go func(document Document, claimToken string) {
			defer wait.Done()
			defer func() { <-sem }()
			appendError(r.reconcileOne(ctx, document, claimToken))
		}(candidate, token)
	}
	wait.Wait()
	if ctx.Err() != nil {
		appendError(ctx.Err())
	}
	return errors.Join(runErrors...)
}

// Run starts the immediate-plus-periodic loop and returns after cancellation
// has stopped new claims and all in-flight work has completed or been
// cancelled by the caller's context.
func (r *Reconciler) Run(ctx context.Context) {
	if ctx == nil {
		ctx = context.Background()
	}
	defer r.once.Do(func() { close(r.done) })
	for {
		if ctx.Err() != nil {
			return
		}
		if err := r.RunOnce(ctx); err != nil && ctx.Err() == nil && r.logger != nil {
			r.logger.Error("knowledge document reconciliation failed", "error", err)
		}
		timer := time.NewTimer(r.cfg.Interval)
		select {
		case <-ctx.Done():
			if !timer.Stop() {
				<-timer.C
			}
			return
		case <-timer.C:
		}
	}
}

// Wait waits until a Run invocation has stopped. It is used by process
// shutdown to make the scheduler lifecycle explicit.
func (r *Reconciler) Wait(ctx context.Context) error {
	if ctx == nil {
		ctx = context.Background()
	}
	select {
	case <-r.done:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (r *Reconciler) reconcileOne(ctx context.Context, document Document, token string) error {
	operationCtx, cancel := context.WithTimeout(ctx, r.cfg.Timeout)
	requestID := "reconcile-" + document.DocumentID + "-" + fmt.Sprint(r.sequence.Add(1))
	operationCtx = platformhttp.ContextWithRequestID(operationCtx, requestID)
	metadata := audit.Metadata{RequestID: requestID, RequestMethod: "BACKGROUND", RequestURL: "knowledge_document.reconcile"}
	var err error
	if document.Status == ProductStatusDeleting {
		_, err = r.service.Delete(operationCtx, metadata, document.KnowledgeBaseID, document.DocumentID)
	} else {
		switch document.IndexStatus {
		case IndexStatusPending:
			_, err = r.service.Retry(operationCtx, metadata, document.KnowledgeBaseID, document.DocumentID)
		case IndexStatusQueued, IndexStatusRunning:
			_, err = r.service.Refresh(operationCtx, metadata, document.KnowledgeBaseID, document.DocumentID)
		}
	}
	cancel()
	nextAt := r.now().UTC().Add(r.retryDelay(err != nil))
	if releaseErr := r.release(ctx, document.DocumentID, token, nextAt); releaseErr != nil {
		if err == nil {
			return fmt.Errorf("reconcile document %s: %w", document.DocumentID, releaseErr)
		}
		return fmt.Errorf("reconcile document %s: %w", document.DocumentID, errors.Join(err, releaseErr))
	}
	if err != nil {
		return fmt.Errorf("reconcile document %s: %w", document.DocumentID, err)
	}
	return nil
}

func (r *Reconciler) release(ctx context.Context, documentID, token string, nextAt time.Time) error {
	// A cancelled operation must still be able to release its lease. This is a
	// short database update and does not keep the RAG request alive.
	return r.store.ReleaseReconciliation(context.WithoutCancel(ctx), documentID, token, nextAt)
}

func (r *Reconciler) claimToken(documentID string) string {
	return fmt.Sprintf("reconcile-%s-%d", documentID, r.sequence.Add(1))
}

func (r *Reconciler) leaseDuration() time.Duration {
	lease := r.cfg.Timeout + r.cfg.Interval
	if lease <= 0 {
		return r.cfg.Timeout
	}
	return lease
}

func (r *Reconciler) retryDelay(failed bool) time.Duration {
	if failed && r.cfg.Backoff > 0 {
		return r.cfg.Backoff
	}
	return r.cfg.Interval
}
