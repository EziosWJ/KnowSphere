package knowledgedocument

import (
	"context"
	"errors"
	"io"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestReconcilerRunOnceUsesBoundedCandidatesAndAdvancesPendingAndQueued(t *testing.T) {
	now := time.Date(2026, 8, 18, 12, 0, 0, 0, time.UTC)
	store := newReconciliationStore(
		Document{DocumentID: "doc_pending", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive, IndexStatus: IndexStatusPending, FileID: 1, OriginalName: "pending.md", MimeType: "text/markdown", FileSize: 12, IdempotencyKey: "pending"},
		Document{DocumentID: "doc_queued", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive, IndexStatus: IndexStatusQueued, FileID: 2, OriginalName: "queued.md", MimeType: "text/markdown", FileSize: 12},
		Document{DocumentID: "doc_running", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive, IndexStatus: IndexStatusRunning, FileID: 3, OriginalName: "running.md", MimeType: "text/markdown", FileSize: 12},
	)
	rag := &reconciliationRAG{statuses: map[string]ragclient.DocumentStatus{
		"doc_queued":  {DocumentID: "doc_queued", KnowledgeBaseID: "kb_reconcile", Status: IndexStatusRunning},
		"doc_running": {DocumentID: "doc_running", KnowledgeBaseID: "kb_reconcile", Status: IndexStatusSucceeded},
	}}
	service, err := NewService(store, reconciliationFiles{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	reconciler, err := NewReconciler(service, store, ReconcilerConfig{
		Interval:    time.Minute,
		BatchSize:   2,
		Timeout:     time.Second,
		Backoff:     5 * time.Second,
		Concurrency: 2,
	})
	if err != nil {
		t.Fatalf("NewReconciler() error = %v", err)
	}
	reconciler.now = func() time.Time { return now }

	if err := reconciler.RunOnce(context.Background()); err != nil {
		t.Fatalf("RunOnce() error = %v", err)
	}
	if store.listLimit != 2 {
		t.Fatalf("candidate query limit = %d, want 2", store.listLimit)
	}
	if len(rag.uploads) != 1 || rag.uploads[0].DocumentID != "doc_pending" {
		t.Fatalf("uploads = %#v, want bounded pending submission", rag.uploads)
	}
	if len(rag.statusRequests) != 1 || rag.statusRequests[0] != "doc_queued" {
		t.Fatalf("status requests = %#v, want queued refresh only", rag.statusRequests)
	}
	if store.documents["doc_pending"].IndexStatus != IndexStatusQueued {
		t.Fatalf("pending status = %q, want queued", store.documents["doc_pending"].IndexStatus)
	}
	if store.documents["doc_queued"].IndexStatus != IndexStatusRunning {
		t.Fatalf("queued status = %q, want running", store.documents["doc_queued"].IndexStatus)
	}
	if store.documents["doc_running"].IndexStatus != IndexStatusRunning {
		t.Fatalf("running status = %q, want it outside first batch", store.documents["doc_running"].IndexStatus)
	}
}

func TestReconcilerConcurrentRunsClaimDocumentOnce(t *testing.T) {
	store := newReconciliationStore(Document{
		DocumentID: "doc_once", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive,
		IndexStatus: IndexStatusPending, FileID: 1, OriginalName: "once.md", MimeType: "text/markdown", FileSize: 12, IdempotencyKey: "once",
	})
	rag := &reconciliationRAG{uploadStarted: make(chan struct{}), releaseUpload: make(chan struct{})}
	service, err := NewService(store, reconciliationFiles{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	reconciler, err := NewReconciler(service, store, ReconcilerConfig{
		Interval: time.Minute, BatchSize: 1, Timeout: time.Second, Backoff: time.Second, Concurrency: 1,
	})
	if err != nil {
		t.Fatalf("NewReconciler() error = %v", err)
	}

	firstDone := make(chan error, 1)
	go func() { firstDone <- reconciler.RunOnce(context.Background()) }()
	select {
	case <-rag.uploadStarted:
	case <-time.After(time.Second):
		t.Fatal("first reconciliation did not reach RAG")
	}
	secondDone := make(chan error, 1)
	go func() { secondDone <- reconciler.RunOnce(context.Background()) }()
	if err := <-secondDone; err != nil {
		t.Fatalf("second RunOnce() error = %v", err)
	}
	close(rag.releaseUpload)
	if err := <-firstDone; err != nil {
		t.Fatalf("first RunOnce() error = %v", err)
	}
	if len(rag.uploads) != 1 {
		t.Fatalf("uploads = %d, want one claimed submission", len(rag.uploads))
	}
}

func TestReconcilerDependencyFailureRetainsLastKnownStatusAndHonorsBackoff(t *testing.T) {
	now := time.Date(2026, 8, 18, 12, 0, 0, 0, time.UTC)
	store := newReconciliationStore(Document{
		DocumentID: "doc_unavailable", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive, IndexStatus: IndexStatusRunning,
	})
	rag := &reconciliationRAG{err: errors.New("transport details must not be persisted")}
	service, err := NewService(store, reconciliationFiles{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	reconciler, err := NewReconciler(service, store, ReconcilerConfig{
		Interval: time.Minute, BatchSize: 1, Timeout: time.Second, Backoff: 10 * time.Second, Concurrency: 1,
	})
	if err != nil {
		t.Fatalf("NewReconciler() error = %v", err)
	}
	reconciler.now = func() time.Time { return now }

	if err := reconciler.RunOnce(context.Background()); err == nil {
		t.Fatal("RunOnce() error = nil, want dependency failure")
	}
	document := store.documents["doc_unavailable"]
	if document.IndexStatus != IndexStatusRunning {
		t.Fatalf("status = %q, want last-known running status", document.IndexStatus)
	}
	if document.SyncErrorCode != "RAG_DEPENDENCY_ERROR" || document.SyncErrorMessage != "RAG 请求失败" {
		t.Fatalf("sync failure = %#v, want safe stable dependency error", document)
	}
	if store.listCalls != 1 {
		t.Fatalf("candidate query calls = %d, want 1", store.listCalls)
	}
	if err := reconciler.RunOnce(context.Background()); err != nil {
		t.Fatalf("RunOnce() during backoff error = %v", err)
	}
	if store.listCalls != 2 || rag.statusCallCount != 1 {
		t.Fatalf("backoff execution = list %d/status %d, want no second status request", store.listCalls, rag.statusCallCount)
	}

	now = now.Add(10 * time.Second)
	if err := reconciler.RunOnce(context.Background()); err == nil {
		t.Fatal("RunOnce() after backoff error = nil, want dependency failure")
	}
	if rag.statusCallCount != 2 {
		t.Fatalf("status request count after backoff = %d, want 2", rag.statusCallCount)
	}
}

func TestReconcilerDeletingDocumentTakesDeletePathBeforeExecutionStatus(t *testing.T) {
	store := newReconciliationStore(Document{
		DocumentID: "doc_deleting", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusDeleting,
		IndexStatus: IndexStatusRunning, FileID: 9,
	})
	rag := &reconciliationRAG{}
	service, err := NewService(store, reconciliationFiles{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	reconciler, err := NewReconciler(service, store, ReconcilerConfig{
		Interval: time.Minute, BatchSize: 1, Timeout: time.Second, Backoff: time.Second, Concurrency: 1,
	})
	if err != nil {
		t.Fatalf("NewReconciler() error = %v", err)
	}

	if err := reconciler.RunOnce(context.Background()); err != nil {
		t.Fatalf("RunOnce() error = %v", err)
	}
	if rag.deleteCalls != 1 {
		t.Fatalf("delete calls = %d, want 1", rag.deleteCalls)
	}
	if len(rag.uploads) != 0 || len(rag.statusRequests) != 0 {
		t.Fatalf("execution calls = uploads:%d status:%d, want none", len(rag.uploads), len(rag.statusRequests))
	}
	if got := store.documents["doc_deleting"].Status; got != ProductStatusDeleted {
		t.Fatalf("status = %q, want deleted", got)
	}
}

func TestReconcilerTimeoutRetainsLastKnownStatusWithSafeFailure(t *testing.T) {
	store := newReconciliationStore(Document{
		DocumentID: "doc_timeout", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive, IndexStatus: IndexStatusRunning,
	})
	rag := &reconciliationRAG{waitForContext: true}
	service, err := NewService(store, reconciliationFiles{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	reconciler, err := NewReconciler(service, store, ReconcilerConfig{
		Interval: time.Minute, BatchSize: 1, Timeout: 20 * time.Millisecond, Backoff: time.Second, Concurrency: 1,
	})
	if err != nil {
		t.Fatalf("NewReconciler() error = %v", err)
	}

	if err := reconciler.RunOnce(context.Background()); err == nil {
		t.Fatal("RunOnce() error = nil, want timeout")
	}
	document := store.documents["doc_timeout"]
	if document.IndexStatus != IndexStatusRunning || document.SyncErrorCode != "RAG_DEPENDENCY_ERROR" || document.SyncErrorMessage != "RAG 请求失败" {
		t.Fatalf("timeout projection = %#v, want running with safe dependency failure", document)
	}
}

func TestReconcilerRunStopsAndWaitsForInFlightWork(t *testing.T) {
	store := newReconciliationStore(Document{
		DocumentID: "doc_shutdown", KnowledgeBaseID: "kb_reconcile", Status: ProductStatusActive, IndexStatus: IndexStatusRunning,
	})
	rag := &reconciliationRAG{statusStarted: make(chan struct{}), releaseStatus: make(chan struct{})}
	service, err := NewService(store, reconciliationFiles{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	reconciler, err := NewReconciler(service, store, ReconcilerConfig{
		Interval: time.Hour, BatchSize: 1, Timeout: time.Second, Backoff: time.Second, Concurrency: 1,
	})
	if err != nil {
		t.Fatalf("NewReconciler() error = %v", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() { reconciler.Run(ctx); close(done) }()
	select {
	case <-rag.statusStarted:
	case <-time.After(time.Second):
		t.Fatal("reconciler did not start in-flight work")
	}
	cancel()
	close(rag.releaseStatus)
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("reconciler did not wait for in-flight work after cancellation")
	}
}

type reconciliationStore struct {
	*fakeStore
	mu        sync.Mutex
	claims    map[string]string
	next      map[string]time.Time
	listLimit int
	listCalls int
}

func newReconciliationStore(documents ...Document) *reconciliationStore {
	values := make(map[string]Document, len(documents))
	for _, document := range documents {
		values[document.DocumentID] = document
	}
	return &reconciliationStore{
		fakeStore: &fakeStore{documents: values},
		claims:    make(map[string]string),
		next:      make(map[string]time.Time),
	}
}

func (s *reconciliationStore) ListReconciliationCandidates(_ context.Context, now time.Time, limit int) ([]Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.listLimit, s.listCalls = limit, s.listCalls+1
	values := make([]Document, 0, len(s.documents))
	for _, document := range s.documents {
		if document.Status != ProductStatusDeleting &&
			(document.Status != ProductStatusActive || !isReconciliationStatus(document.IndexStatus)) {
			continue
		}
		if next, ok := s.next[document.DocumentID]; ok && next.After(now) {
			continue
		}
		if _, claimed := s.claims[document.DocumentID]; claimed {
			continue
		}
		values = append(values, document)
	}
	sort.Slice(values, func(i, j int) bool { return values[i].DocumentID < values[j].DocumentID })
	if len(values) > limit {
		values = values[:limit]
	}
	return values, nil
}

func (s *reconciliationStore) ClaimReconciliation(_ context.Context, documentID, token string, now, until time.Time) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, claimed := s.claims[documentID]; claimed {
		return false, nil
	}
	document, ok := s.documents[documentID]
	if !ok || (document.Status != ProductStatusDeleting &&
		(document.Status != ProductStatusActive || !isReconciliationStatus(document.IndexStatus))) {
		return false, nil
	}
	if next, ok := s.next[documentID]; ok && next.After(now) {
		return false, nil
	}
	s.claims[documentID] = token
	return !until.IsZero(), nil
}

func (s *reconciliationStore) ReleaseReconciliation(_ context.Context, documentID, token string, nextAt time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.claims[documentID] == token {
		delete(s.claims, documentID)
		s.next[documentID] = nextAt
	}
	return nil
}

func (s *reconciliationStore) FindKnowledgeBase(ctx context.Context, id string) (*knowledgebase.KnowledgeBase, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.FindKnowledgeBase(ctx, id)
}

func (s *reconciliationStore) FindByIdempotencyKey(ctx context.Context, knowledgeBaseID, key string) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.FindByIdempotencyKey(ctx, knowledgeBaseID, key)
}

func (s *reconciliationStore) CreatePending(ctx context.Context, document Document) (Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.CreatePending(ctx, document)
}

func (s *reconciliationStore) Find(ctx context.Context, id string) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.Find(ctx, id)
}

func (s *reconciliationStore) FindForDelete(_ context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	document, ok := s.documents[documentID]
	if !ok || document.KnowledgeBaseID != knowledgeBaseID {
		return nil, ErrNotFound
	}
	return &document, nil
}

func (s *reconciliationStore) MarkDeleting(_ context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	document, ok := s.documents[documentID]
	if !ok || document.KnowledgeBaseID != knowledgeBaseID {
		return nil, ErrNotFound
	}
	if document.Status == ProductStatusActive {
		document.Status = ProductStatusDeleting
		s.documents[documentID] = document
	}
	return &document, nil
}

func (s *reconciliationStore) MarkDeleted(_ context.Context, documentID string, _ audit.Event) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	document, ok := s.documents[documentID]
	if !ok {
		return nil, ErrNotFound
	}
	if document.Status == ProductStatusDeleted {
		return &document, nil
	}
	if document.Status != ProductStatusDeleting {
		return nil, ErrConflict
	}
	document.Status = ProductStatusDeleted
	s.documents[documentID] = document
	return &document, nil
}

func (s *reconciliationStore) FindInKnowledgeBase(ctx context.Context, knowledgeBaseID, id string) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.FindInKnowledgeBase(ctx, knowledgeBaseID, id)
}

func (s *reconciliationStore) Page(ctx context.Context, knowledgeBaseID string, query PageQuery) (Page, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.Page(ctx, knowledgeBaseID, query)
}

func (s *reconciliationStore) MarkPending(ctx context.Context, id string, failure SyncFailure) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.MarkPending(ctx, id, failure)
}

func (s *reconciliationStore) MarkAccepted(ctx context.Context, id string, projection ragclient.DocumentProjection, event audit.Event) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.MarkAccepted(ctx, id, projection, event)
}

func (s *reconciliationStore) MarkRefreshed(ctx context.Context, id string, projection ragclient.DocumentStatus, refreshedAt time.Time) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.MarkRefreshed(ctx, id, projection, refreshedAt)
}

func (s *reconciliationStore) MarkRefreshFailure(ctx context.Context, id string, failure SyncFailure, refreshedAt time.Time) (*Document, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.fakeStore.MarkRefreshFailure(ctx, id, failure, refreshedAt)
}

type reconciliationFiles struct{}

func (reconciliationFiles) UploadReader(context.Context, filemgmt.AuditMetadata, string, string, int64, io.Reader, string, string) (filemgmt.File, error) {
	return filemgmt.File{}, nil
}

func (reconciliationFiles) Open(context.Context, int64, bool) (filemgmt.FileResource, error) {
	return filemgmt.FileResource{Reader: reconciliationReadCloser{Reader: strings.NewReader("# document")}}, nil
}

func (reconciliationFiles) Delete(context.Context, filemgmt.AuditMetadata, int64) error { return nil }

type reconciliationReadCloser struct{ *strings.Reader }

func (reconciliationReadCloser) Close() error { return nil }

type reconciliationRAG struct {
	mu              sync.Mutex
	err             error
	statuses        map[string]ragclient.DocumentStatus
	uploads         []ragclient.DocumentUpload
	statusRequests  []string
	statusCallCount int
	deleteCalls     int
	uploadStarted   chan struct{}
	releaseUpload   chan struct{}
	statusStarted   chan struct{}
	releaseStatus   chan struct{}
	waitForContext  bool
}

func (r *reconciliationRAG) UploadDocument(ctx context.Context, upload ragclient.DocumentUpload) (ragclient.DocumentProjection, error) {
	r.mu.Lock()
	r.uploads = append(r.uploads, upload)
	if r.uploadStarted != nil {
		close(r.uploadStarted)
	}
	r.mu.Unlock()
	if r.releaseUpload != nil {
		select {
		case <-r.releaseUpload:
		case <-ctx.Done():
			return ragclient.DocumentProjection{}, ctx.Err()
		}
	}
	if r.err != nil {
		return ragclient.DocumentProjection{}, r.err
	}
	return ragclient.DocumentProjection{DocumentID: upload.DocumentID, KnowledgeBaseID: upload.KnowledgeBaseID, Status: IndexStatusQueued, IndexJob: ragclient.IndexJob{JobID: "job_" + upload.DocumentID}}, nil
}

func (r *reconciliationRAG) GetDocumentStatus(ctx context.Context, _, documentID string) (ragclient.DocumentStatus, error) {
	r.mu.Lock()
	r.statusCallCount++
	r.statusRequests = append(r.statusRequests, documentID)
	if r.statusStarted != nil {
		close(r.statusStarted)
	}
	r.mu.Unlock()
	if r.waitForContext {
		<-ctx.Done()
		return ragclient.DocumentStatus{}, ctx.Err()
	}
	if r.releaseStatus != nil {
		select {
		case <-r.releaseStatus:
		case <-ctx.Done():
			return ragclient.DocumentStatus{}, ctx.Err()
		}
	}
	if r.err != nil {
		return ragclient.DocumentStatus{}, r.err
	}
	if status, ok := r.statuses[documentID]; ok {
		return status, nil
	}
	return ragclient.DocumentStatus{DocumentID: documentID, KnowledgeBaseID: "kb_reconcile", Status: IndexStatusQueued}, nil
}

func (r *reconciliationRAG) DeleteDocument(context.Context, string, string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.deleteCalls++
	return r.err
}

func isReconciliationStatus(status string) bool {
	return status == IndexStatusPending || status == IndexStatusQueued || status == IndexStatusRunning
}
