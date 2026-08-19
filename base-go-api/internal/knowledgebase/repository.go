package knowledgebase

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

type Repository struct{ db *gorm.DB }

var _ Store = (*Repository)(nil)

func NewRepository(db *gorm.DB) *Repository { return &Repository{db: db} }

func (r *Repository) Create(ctx context.Context, value KnowledgeBase) (KnowledgeBase, error) {
	if err := r.db.WithContext(ctx).Create(&value).Error; err != nil {
		if isUniqueViolation(err) {
			return KnowledgeBase{}, ErrConflict
		}
		return KnowledgeBase{}, fmt.Errorf("create knowledge base: %w", err)
	}
	return value, nil
}

func (r *Repository) Find(ctx context.Context, id string) (*KnowledgeBase, error) {
	var value KnowledgeBase
	err := r.db.WithContext(ctx).Where("knowledge_base_id = ?", id).Take(&value).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("find knowledge base: %w", err)
	}
	return &value, nil
}

func (r *Repository) Page(ctx context.Context, query PageQuery) (Page, error) {
	page := Page{Page: query.Page, PageSize: query.PageSize, Records: []KnowledgeBase{}}
	db := r.db.WithContext(ctx).Model(&KnowledgeBase{})
	if err := db.Count(&page.Total).Error; err != nil {
		return page, fmt.Errorf("count knowledge bases: %w", err)
	}
	if err := db.Order("created_at DESC, knowledge_base_id DESC").
		Offset((query.Page - 1) * query.PageSize).Limit(query.PageSize).Find(&page.Records).Error; err != nil {
		return page, fmt.Errorf("list knowledge bases: %w", err)
	}
	return page, nil
}

func (r *Repository) Update(ctx context.Context, value KnowledgeBase) (KnowledgeBase, error) {
	result := r.db.WithContext(ctx).Model(&KnowledgeBase{}).
		Where("knowledge_base_id = ?", value.KnowledgeBaseID).
		Updates(map[string]any{
			"name":                value.Name,
			"description":         value.Description,
			"rag_profile_id":      value.RAGProfileID,
			"rag_profile_version": value.RAGProfileVersion,
			"status":              value.Status,
			"sync_status":         value.SyncStatus,
			"sync_error_stage":    value.SyncErrorStage,
			"sync_error_code":     value.SyncErrorCode,
			"sync_error_message":  value.SyncErrorMessage,
			"updated_at":          value.UpdatedAt,
		})
	if result.Error != nil {
		if isUniqueViolation(result.Error) {
			return KnowledgeBase{}, ErrConflict
		}
		return KnowledgeBase{}, fmt.Errorf("update knowledge base: %w", result.Error)
	}
	if result.RowsAffected != 1 {
		return KnowledgeBase{}, ErrNotFound
	}
	return value, nil
}

func (r *Repository) MarkPending(ctx context.Context, id string) error {
	result := r.db.WithContext(ctx).Model(&KnowledgeBase{}).
		Where("knowledge_base_id = ?", id).
		Updates(map[string]any{
			"sync_status":        SyncStatusPending,
			"sync_error_stage":   "",
			"sync_error_code":    "",
			"sync_error_message": "",
			"updated_at":         time.Now().UTC(),
		})
	if result.Error != nil {
		return fmt.Errorf("mark knowledge base sync pending: %w", result.Error)
	}
	if result.RowsAffected != 1 {
		return ErrNotFound
	}
	return nil
}

func (r *Repository) MarkSynced(ctx context.Context, id string, projection ragclient.Projection, event AuditEvent) (*KnowledgeBase, error) {
	var value KnowledgeBase
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		updates := map[string]any{
			"sync_status":              SyncStatusSucceeded,
			"sync_error_stage":         "",
			"sync_error_code":          "",
			"sync_error_message":       "",
			"rag_active_index_version": projection.ActiveIndexVersion,
			"embedding_model_alias":    projection.EmbeddingModelAlias,
			"embedding_dimension":      projection.EmbeddingDimension,
			"updated_at":               time.Now().UTC(),
		}
		result := tx.Model(&KnowledgeBase{}).Where("knowledge_base_id = ?", id).Updates(updates)
		if result.Error != nil {
			return fmt.Errorf("mark knowledge base sync succeeded: %w", result.Error)
		}
		if result.RowsAffected != 1 {
			return ErrNotFound
		}
		if err := audit.RecordOn(ctx, tx, event); err != nil {
			return fmt.Errorf("record knowledge base audit: %w", err)
		}
		return tx.Where("knowledge_base_id = ?", id).Take(&value).Error
	})
	if err != nil {
		return nil, err
	}
	return &value, nil
}

func (r *Repository) MarkFailed(ctx context.Context, id string, failure SyncFailure) (*KnowledgeBase, error) {
	result := r.db.WithContext(ctx).Model(&KnowledgeBase{}).
		Where("knowledge_base_id = ?", id).
		Updates(map[string]any{
			"sync_status":        SyncStatusFailed,
			"sync_error_stage":   failure.Stage,
			"sync_error_code":    failure.Code,
			"sync_error_message": failure.Message,
			"updated_at":         time.Now().UTC(),
		})
	if result.Error != nil {
		return nil, fmt.Errorf("mark knowledge base sync failed: %w", result.Error)
	}
	if result.RowsAffected != 1 {
		return nil, ErrNotFound
	}
	return r.Find(ctx, id)
}

// HasNonDeletedDocuments is deliberately a product-side preflight check. A
// knowledge base is never deleted by cascading its documents; deleting and
// active product documents both block the operation.
func (r *Repository) HasNonDeletedDocuments(ctx context.Context, id string) (bool, error) {
	var count int64
	if err := r.db.WithContext(ctx).Table("knowledge_document").
		Where("knowledge_base_id = ? AND status <> ?", id, "deleted").Count(&count).Error; err != nil {
		return false, fmt.Errorf("count knowledge base documents for deletion: %w", err)
	}
	return count > 0, nil
}

// MarkDeleted finalizes a product knowledge-base deletion after the RAG
// execution projection has acknowledged cleanup. It rechecks the document
// invariant under a row lock so a concurrent upload cannot turn deletion into
// an implicit cascade.
func (r *Repository) MarkDeleted(ctx context.Context, id string, event AuditEvent) (*KnowledgeBase, error) {
	var value KnowledgeBase
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).
			Where("knowledge_base_id = ?", id).Take(&value).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return ErrNotFound
			}
			return fmt.Errorf("lock knowledge base for deletion: %w", err)
		}
		if value.Status == ProductStatusDeleted {
			return nil
		}
		var count int64
		if err := tx.Table("knowledge_document").
			Where("knowledge_base_id = ? AND status <> ?", id, "deleted").Count(&count).Error; err != nil {
			return fmt.Errorf("check knowledge base documents for deletion: %w", err)
		}
		if count > 0 {
			return ErrConflict
		}
		result := tx.Model(&KnowledgeBase{}).
			Where("knowledge_base_id = ? AND status = ?", id, ProductStatusActive).
			Updates(map[string]any{"status": ProductStatusDeleted, "updated_at": time.Now().UTC()})
		if result.Error != nil {
			return fmt.Errorf("mark knowledge base deleted: %w", result.Error)
		}
		if result.RowsAffected != 1 {
			return ErrNotFound
		}
		if err := audit.RecordOn(ctx, tx, event); err != nil {
			return fmt.Errorf("record knowledge base deletion audit: %w", err)
		}
		return tx.Where("knowledge_base_id = ?", id).Take(&value).Error
	})
	if err != nil {
		return nil, err
	}
	return &value, nil
}

func isUniqueViolation(err error) bool {
	return errors.Is(err, gorm.ErrDuplicatedKey) || strings.Contains(err.Error(), "duplicate key")
}
