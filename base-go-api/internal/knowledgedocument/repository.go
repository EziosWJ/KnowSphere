package knowledgedocument

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

type Repository struct{ db *gorm.DB }

var _ Store = (*Repository)(nil)
var _ ReconciliationStore = (*Repository)(nil)

func NewRepository(db *gorm.DB) *Repository { return &Repository{db: db} }

func (r *Repository) FindKnowledgeBase(ctx context.Context, id string) (*knowledgebase.KnowledgeBase, error) {
	var value knowledgebase.KnowledgeBase
	err := r.db.WithContext(ctx).Where("knowledge_base_id = ?", id).Take(&value).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("find knowledge base for document: %w", err)
	}
	return &value, nil
}

func (r *Repository) FindByIdempotencyKey(ctx context.Context, knowledgeBaseID, key string) (*Document, error) {
	var value Document
	err := r.db.WithContext(ctx).
		Where("knowledge_base_id = ? AND idempotency_key = ? AND status <> ?", knowledgeBaseID, key, ProductStatusDeleted).
		Take(&value).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("find document by idempotency key: %w", err)
	}
	return &value, nil
}

func (r *Repository) CreatePending(ctx context.Context, value Document) (Document, error) {
	if err := r.db.WithContext(ctx).Create(&value).Error; err != nil {
		if isUniqueViolation(err) {
			return Document{}, ErrConflict
		}
		return Document{}, fmt.Errorf("create pending knowledge document: %w", err)
	}
	return value, nil
}

func (r *Repository) Find(ctx context.Context, id string) (*Document, error) {
	return r.find(ctx, "document_id = ?", id)
}

func (r *Repository) FindInKnowledgeBase(ctx context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	return r.find(ctx, "knowledge_base_id = ? AND document_id = ?", knowledgeBaseID, documentID)
}

// FindForDelete keeps a deleting record (and its file/storage locator) visible
// so a lost RAG response can be retried. Deleted records are returned as an
// idempotent terminal state; normal read/list methods continue to hide them.
func (r *Repository) FindForDelete(ctx context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	var value Document
	err := r.db.WithContext(ctx).
		Where("knowledge_base_id = ? AND document_id = ?", knowledgeBaseID, documentID).
		Take(&value).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("find knowledge document for deletion: %w", err)
	}
	return &value, nil
}

func (r *Repository) MarkDeleting(ctx context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	result := r.db.WithContext(ctx).Model(&Document{}).
		Where("knowledge_base_id = ? AND document_id = ? AND status IN ?", knowledgeBaseID, documentID, []string{ProductStatusActive, ProductStatusDeleting}).
		Updates(map[string]any{"status": ProductStatusDeleting, "updated_at": time.Now().UTC()})
	if result.Error != nil {
		return nil, fmt.Errorf("mark knowledge document deleting: %w", result.Error)
	}
	return r.FindForDelete(ctx, knowledgeBaseID, documentID)
}

// MarkDeleted finalizes a document only after the caller has confirmed RAG
// and file cleanup. It intentionally does not rely on foreign-key cascades;
// child execution records are removed by RAG before this product transition.
func (r *Repository) MarkDeleted(ctx context.Context, documentID string, event audit.Event) (*Document, error) {
	var value Document
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).
			Where("document_id = ?", documentID).Take(&value).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return ErrNotFound
			}
			return fmt.Errorf("lock knowledge document for deletion: %w", err)
		}
		if value.Status == ProductStatusDeleted {
			return nil
		}
		if value.Status != ProductStatusDeleting {
			return ErrConflict
		}
		result := tx.Model(&Document{}).
			Where("document_id = ? AND status = ?", documentID, ProductStatusDeleting).
			Updates(map[string]any{"status": ProductStatusDeleted, "updated_at": time.Now().UTC()})
		if result.Error != nil {
			return fmt.Errorf("mark knowledge document deleted: %w", result.Error)
		}
		if result.RowsAffected != 1 {
			return ErrConflict
		}
		if err := audit.RecordOn(ctx, tx, event); err != nil {
			return fmt.Errorf("record knowledge document deletion audit: %w", err)
		}
		return tx.Where("document_id = ?", documentID).Take(&value).Error
	})
	if err != nil {
		return nil, err
	}
	return &value, nil
}

func (r *Repository) find(ctx context.Context, query string, args ...any) (*Document, error) {
	var value Document
	err := r.db.WithContext(ctx).
		Where(query+" AND status <> ?", append(args, ProductStatusDeleted)...).
		Take(&value).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("find knowledge document: %w", err)
	}
	return &value, nil
}

func (r *Repository) Page(ctx context.Context, knowledgeBaseID string, query PageQuery) (Page, error) {
	page := Page{Page: query.Page, PageSize: query.PageSize, Records: []Document{}}
	db := r.db.WithContext(ctx).Model(&Document{}).
		Where("knowledge_base_id = ? AND status <> ?", knowledgeBaseID, ProductStatusDeleted)
	if err := db.Count(&page.Total).Error; err != nil {
		return page, fmt.Errorf("count knowledge documents: %w", err)
	}
	if err := db.Order("created_at DESC, document_id DESC").
		Offset((query.Page - 1) * query.PageSize).Limit(query.PageSize).Find(&page.Records).Error; err != nil {
		return page, fmt.Errorf("list knowledge documents: %w", err)
	}
	return page, nil
}

func (r *Repository) ListReconciliationCandidates(ctx context.Context, now time.Time, limit int) ([]Document, error) {
	if limit <= 0 {
		return []Document{}, nil
	}
	values := make([]Document, 0, limit)
	err := r.db.WithContext(ctx).
		Where("(status = ? AND index_status IN ?) OR status = ?", ProductStatusActive, []string{
			IndexStatusPending, IndexStatusQueued, IndexStatusRunning,
		}, ProductStatusDeleting).
		Where("(reconcile_next_at IS NULL OR reconcile_next_at <= ?)", now).
		Where("(reconcile_claimed_until IS NULL OR reconcile_claimed_until <= ?)", now).
		Order("updated_at ASC, document_id ASC").
		Limit(limit).
		Find(&values).Error
	if err != nil {
		return nil, fmt.Errorf("list knowledge document reconciliation candidates: %w", err)
	}
	return values, nil
}

func (r *Repository) ClaimReconciliation(
	ctx context.Context, documentID, token string, now, until time.Time,
) (bool, error) {
	if strings.TrimSpace(documentID) == "" || strings.TrimSpace(token) == "" {
		return false, ErrInvalid
	}
	result := r.db.WithContext(ctx).Model(&Document{}).
		Where("document_id = ? AND ((status = ? AND index_status IN ?) OR status = ?)", documentID, ProductStatusActive, []string{
			IndexStatusPending, IndexStatusQueued, IndexStatusRunning,
		}, ProductStatusDeleting).
		Where("(reconcile_next_at IS NULL OR reconcile_next_at <= ?)", now).
		Where("(reconcile_claimed_until IS NULL OR reconcile_claimed_until <= ?)", now).
		Updates(map[string]any{
			"reconcile_claimed_by":    token,
			"reconcile_claimed_until": until,
		})
	if result.Error != nil {
		return false, fmt.Errorf("claim knowledge document reconciliation: %w", result.Error)
	}
	return result.RowsAffected == 1, nil
}

func (r *Repository) ReleaseReconciliation(
	ctx context.Context, documentID, token string, nextAt time.Time,
) error {
	result := r.db.WithContext(ctx).Model(&Document{}).
		Where("document_id = ? AND reconcile_claimed_by = ?", documentID, token).
		Updates(map[string]any{
			"reconcile_claimed_by":    "",
			"reconcile_claimed_until": nil,
			"reconcile_next_at":       nextAt,
		})
	if result.Error != nil {
		return fmt.Errorf("release knowledge document reconciliation: %w", result.Error)
	}
	return nil
}

func (r *Repository) MarkPending(ctx context.Context, id string, failure SyncFailure) (*Document, error) {
	result := r.db.WithContext(ctx).Model(&Document{}).
		Where("document_id = ? AND status <> ? AND index_status = ?", id, ProductStatusDeleted, IndexStatusPending).
		Updates(map[string]any{
			"index_status":       IndexStatusPending,
			"sync_error_stage":   failure.Stage,
			"sync_error_code":    failure.Code,
			"sync_error_message": failure.Message,
			"updated_at":         time.Now().UTC(),
		})
	if result.Error != nil {
		return nil, fmt.Errorf("mark knowledge document pending: %w", result.Error)
	}
	if result.RowsAffected != 1 {
		return r.Find(ctx, id)
	}
	return r.Find(ctx, id)
}

func (r *Repository) MarkAccepted(ctx context.Context, id string, projection ragclient.DocumentProjection, event audit.Event) (*Document, error) {
	value := Document{}
	status := projection.Status
	if status == "" {
		status = IndexStatusQueued
	}
	updates := map[string]any{
		"index_status":       status,
		"rag_index_version":  projection.ActiveIndexVersion,
		"rag_chunk_count":    projection.IndexVersion.ChunkCount,
		"rag_job_id":         projection.IndexJob.JobID,
		"rag_attempts":       0,
		"rag_queued_at":      nil,
		"rag_started_at":     nil,
		"rag_finished_at":    nil,
		"last_refreshed_at":  nil,
		"sync_error_stage":   "",
		"sync_error_code":    "",
		"sync_error_message": "",
		"updated_at":         time.Now().UTC(),
	}
	if projection.IndexVersion.Version > 0 {
		updates["rag_target_index_version"] = projection.IndexVersion.Version
	}
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		result := tx.Model(&Document{}).
			Where("document_id = ? AND status <> ? AND index_status IN ?", id, ProductStatusDeleted, []string{IndexStatusPending, IndexStatusFailed}).
			Updates(updates)
		if result.Error != nil {
			return fmt.Errorf("mark knowledge document accepted: %w", result.Error)
		}
		if result.RowsAffected != 1 {
			if err := tx.Where("document_id = ? AND status <> ?", id, ProductStatusDeleted).Take(&value).Error; err != nil {
				if errors.Is(err, gorm.ErrRecordNotFound) {
					return ErrNotFound
				}
				return fmt.Errorf("load concurrently accepted knowledge document: %w", err)
			}
			if value.RAGJobID == projection.IndexJob.JobID && value.RAGTargetIndexVersion != nil &&
				*value.RAGTargetIndexVersion == projection.IndexVersion.Version {
				return nil
			}
			return ErrConflict
		}
		if err := audit.RecordOn(ctx, tx, event); err != nil {
			return fmt.Errorf("record knowledge document audit: %w", err)
		}
		return tx.Where("document_id = ?", id).Take(&value).Error
	})
	if err != nil {
		return nil, err
	}
	return &value, nil
}

func (r *Repository) MarkRefreshed(
	ctx context.Context, id string, projection ragclient.DocumentStatus, refreshedAt time.Time,
) (*Document, error) {
	targetVersion := projection.IndexVersion.Version
	if targetVersion < 1 {
		return r.Find(ctx, id)
	}
	status := executionStatus(projection)
	if status == "" {
		status = IndexStatusQueued
	}
	failure := projectionFailure(projection)
	updates := map[string]any{
		"index_status":             status,
		"rag_index_version":        projection.ActiveIndexVersion,
		"rag_job_id":               projection.IndexJob.JobID,
		"rag_attempts":             projection.IndexJob.Attempts,
		"rag_queued_at":            projection.IndexJob.QueuedAt,
		"rag_started_at":           projection.IndexJob.StartedAt,
		"rag_finished_at":          projection.IndexJob.FinishedAt,
		"last_refreshed_at":        refreshedAt,
		"sync_error_stage":         failure.Stage,
		"sync_error_code":          failure.Code,
		"sync_error_message":       failure.Message,
		"rag_target_index_version": targetVersion,
		"updated_at":               time.Now().UTC(),
	}
	if projection.ActiveChunkCount != nil {
		updates["rag_chunk_count"] = projection.ActiveChunkCount
	} else if projection.ActiveIndexVersion == nil {
		updates["rag_chunk_count"] = nil
	} else if *projection.ActiveIndexVersion == projection.IndexVersion.Version && projection.IndexVersion.ChunkCount != nil {
		updates["rag_chunk_count"] = projection.IndexVersion.ChunkCount
	}
	result := r.db.WithContext(ctx).Model(&Document{}).
		Where(`document_id = ? AND status <> ? AND (
			rag_target_index_version IS NULL OR
			rag_target_index_version < ? OR
			(rag_target_index_version = ? AND `+projectionStatusPredicate(status)+`)
		)`, id, ProductStatusDeleted, targetVersion, targetVersion).
		Updates(updates)
	if result.Error != nil {
		return nil, fmt.Errorf("mark knowledge document refreshed: %w", result.Error)
	}
	if result.RowsAffected != 1 {
		return r.Find(ctx, id)
	}
	return r.Find(ctx, id)
}

func (r *Repository) MarkRefreshFailure(
	ctx context.Context, id string, failure SyncFailure, refreshedAt time.Time,
) (*Document, error) {
	result := r.db.WithContext(ctx).Model(&Document{}).
		Where("document_id = ? AND status <> ?", id, ProductStatusDeleted).
		Updates(map[string]any{
			"last_refreshed_at":  refreshedAt,
			"sync_error_stage":   failure.Stage,
			"sync_error_code":    failure.Code,
			"sync_error_message": failure.Message,
			"updated_at":         time.Now().UTC(),
		})
	if result.Error != nil {
		return nil, fmt.Errorf("mark knowledge document refresh failure: %w", result.Error)
	}
	if result.RowsAffected != 1 {
		return nil, ErrNotFound
	}
	return r.Find(ctx, id)
}

func projectionFailure(projection ragclient.DocumentStatus) SyncFailure {
	if executionStatus(projection) != IndexStatusFailed {
		return SyncFailure{}
	}
	errorValue := projection.IndexJob.Error
	code := projection.IndexJob.ErrorCode
	stage := projection.IndexJob.ErrorStage
	message := projection.IndexJob.ErrorMessage
	if errorValue != nil {
		if code == "" {
			code = errorValue.Code
		}
		if stage == "" {
			stage = errorValue.Stage
		}
		if message == "" {
			message = errorValue.Message
		}
	}
	if code == "" {
		code = "INDEXING_FAILED"
	}
	if stage == "" {
		stage = "worker"
	}
	if message == "" {
		message = "索引 Worker 执行失败"
	}
	return SyncFailure{Stage: stage, Code: code, Message: message}
}

func executionStatus(projection ragclient.DocumentStatus) string {
	if projection.IndexJob.Status != "" {
		return projection.IndexJob.Status
	}
	if projection.IndexVersion.Status != "" {
		return projection.IndexVersion.Status
	}
	return projection.Status
}

func projectionStatusPredicate(status string) string {
	switch status {
	case IndexStatusPending:
		return "index_status = 'pending'"
	case IndexStatusQueued:
		return "index_status IN ('pending', 'queued')"
	case IndexStatusRunning:
		return "index_status IN ('pending', 'queued', 'running')"
	case IndexStatusSucceeded:
		return "index_status IN ('pending', 'queued', 'running', 'succeeded')"
	case IndexStatusFailed:
		return "index_status IN ('pending', 'queued', 'running', 'failed')"
	default:
		return "1 = 0"
	}
}

func isUniqueViolation(err error) bool {
	return errors.Is(err, gorm.ErrDuplicatedKey) || strings.Contains(strings.ToLower(err.Error()), "duplicate key")
}
