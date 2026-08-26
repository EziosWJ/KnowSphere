// Package knowledgedocument owns product knowledge documents and their
// file-backed RAG synchronization projection.
package knowledgedocument

import (
	"context"
	"io"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

const (
	ProductStatusActive   = "active"
	ProductStatusDeleting = "deleting"
	ProductStatusDeleted  = "deleted"

	IndexStatusPending   = "pending"
	IndexStatusQueued    = "queued"
	IndexStatusRunning   = "running"
	IndexStatusSucceeded = "succeeded"
	IndexStatusFailed    = "failed"
)

var productStatuses = map[string]struct{}{
	ProductStatusActive:   {},
	ProductStatusDeleting: {},
	ProductStatusDeleted:  {},
}

var indexStatuses = map[string]struct{}{
	IndexStatusPending:   {},
	IndexStatusQueued:    {},
	IndexStatusRunning:   {},
	IndexStatusSucceeded: {},
	IndexStatusFailed:    {},
}

var (
	ErrNotFound              = errorText("知识文档不存在")
	ErrInvalid               = errorText("知识文档参数错误")
	ErrKnowledgeBaseNotFound = errorText("知识库不存在或不可管理")
	ErrConflict              = errorText("知识文档已存在或内容冲突")
)

func isProductStatus(value string) bool {
	_, ok := productStatuses[value]
	return ok
}

func isIndexStatus(value string) bool {
	_, ok := indexStatuses[value]
	return ok
}

// errorText keeps sentinel errors package-local without exposing a second
// domain error type to handlers.
type errorText string

func (e errorText) Error() string { return string(e) }

type Document struct {
	DocumentID            string     `gorm:"column:document_id;primaryKey" json:"documentId"`
	KnowledgeBaseID       string     `gorm:"column:knowledge_base_id" json:"knowledgeBaseId"`
	FileID                int64      `gorm:"column:file_id" json:"fileId"`
	OriginalName          string     `gorm:"column:original_name" json:"originalName"`
	MimeType              string     `gorm:"column:mime_type" json:"mimeType"`
	FileSize              int64      `gorm:"column:file_size" json:"fileSize"`
	FileMD5               string     `gorm:"column:file_md5" json:"-"`
	Status                string     `gorm:"column:status" json:"status" enums:"active,deleting,deleted"`
	IndexStatus           string     `gorm:"column:index_status" json:"indexStatus" enums:"pending,queued,running,succeeded,failed"`
	IdempotencyKey        string     `gorm:"column:idempotency_key" json:"-"`
	Metadata              string     `gorm:"column:metadata" json:"-"`
	RAGIndexVersion       *int       `gorm:"column:rag_index_version" json:"ragIndexVersion,omitempty"`
	RAGTargetIndexVersion *int       `gorm:"column:rag_target_index_version" json:"-"`
	RAGChunkCount         *int       `gorm:"column:rag_chunk_count" json:"ragChunkCount,omitempty"`
	RAGJobID              string     `gorm:"column:rag_job_id" json:"ragJobId,omitempty"`
	RAGAttempts           int        `gorm:"column:rag_attempts" json:"ragAttempts"`
	RAGQueuedAt           *time.Time `gorm:"column:rag_queued_at" json:"ragQueuedAt,omitempty"`
	RAGStartedAt          *time.Time `gorm:"column:rag_started_at" json:"ragStartedAt,omitempty"`
	RAGFinishedAt         *time.Time `gorm:"column:rag_finished_at" json:"ragFinishedAt,omitempty"`
	LastRefreshedAt       *time.Time `gorm:"column:last_refreshed_at" json:"lastRefreshedAt,omitempty"`
	ReconcileNextAt       *time.Time `gorm:"column:reconcile_next_at" json:"-"`
	ReconcileClaimedBy    string     `gorm:"column:reconcile_claimed_by" json:"-"`
	ReconcileClaimedUntil *time.Time `gorm:"column:reconcile_claimed_until" json:"-"`
	SyncErrorStage        string     `gorm:"column:sync_error_stage" json:"syncErrorStage,omitempty"`
	SyncErrorCode         string     `gorm:"column:sync_error_code" json:"syncErrorCode,omitempty"`
	SyncErrorMessage      string     `gorm:"column:sync_error_message" json:"syncErrorMessage,omitempty"`
	CreatedAt             time.Time  `gorm:"column:created_at" json:"createdAt"`
	UpdatedAt             time.Time  `gorm:"column:updated_at" json:"updatedAt"`
}

func (Document) TableName() string { return "knowledge_document" }

type UploadInput struct {
	KnowledgeBaseID string
	Filename        string
	MediaType       string
	Size            int64
	Reader          io.Reader
	Metadata        string
	IdempotencyKey  string
}

type PageQuery struct {
	Page     int
	PageSize int
}

type Page struct {
	Records  []Document `json:"records"`
	Total    int64      `json:"total"`
	Page     int        `json:"page"`
	PageSize int        `json:"pageSize"`
}

type SyncFailure struct {
	Stage     string
	Code      string
	Message   string
	Retryable bool
}

type SyncOperationError struct {
	Code       string
	Message    string
	Stage      string
	Retryable  bool
	RequestID  string
	HTTPStatus int
	Cause      error
}

func (e *SyncOperationError) Error() string {
	if e == nil {
		return "知识文档同步失败"
	}
	if e.Code == "" {
		return e.Message
	}
	return e.Code + ": " + e.Message
}

func (e *SyncOperationError) Unwrap() error { return e.Cause }

type Store interface {
	FindKnowledgeBase(context.Context, string) (*knowledgebase.KnowledgeBase, error)
	FindByIdempotencyKey(context.Context, string, string) (*Document, error)
	CreatePending(context.Context, Document) (Document, error)
	Find(context.Context, string) (*Document, error)
	FindInKnowledgeBase(context.Context, string, string) (*Document, error)
	Page(context.Context, string, PageQuery) (Page, error)
	MarkPending(context.Context, string, SyncFailure) (*Document, error)
	MarkAccepted(context.Context, string, ragclient.DocumentProjection, audit.Event) (*Document, error)
	MarkRefreshed(context.Context, string, ragclient.DocumentStatus, time.Time) (*Document, error)
	MarkRefreshFailure(context.Context, string, SyncFailure, time.Time) (*Document, error)
}

// DeletionStore is the persistence seam for the product deletion state
// machine. Keeping it additive avoids burdening read/sync-only test doubles.
type DeletionStore interface {
	FindForDelete(context.Context, string, string) (*Document, error)
	MarkDeleting(context.Context, string, string) (*Document, error)
	MarkDeleted(context.Context, string, audit.Event) (*Document, error)
}

// ReconciliationStore is the durable scheduling seam used by the background
// reconciler. Claiming is a short lease so a crashed API process does not
// strand a document forever, while concurrent processes do not submit the
// same pending document at the same time.
type ReconciliationStore interface {
	ListReconciliationCandidates(context.Context, time.Time, int) ([]Document, error)
	ClaimReconciliation(context.Context, string, string, time.Time, time.Time) (bool, error)
	ReleaseReconciliation(context.Context, string, string, time.Time) error
}

type FileGateway interface {
	UploadReader(context.Context, filemgmt.AuditMetadata, string, string, int64, io.Reader, string, string) (filemgmt.File, error)
	Open(context.Context, int64, bool) (filemgmt.FileResource, error)
	Delete(context.Context, filemgmt.AuditMetadata, int64) error
}

type RAGClient interface {
	UploadDocument(context.Context, ragclient.DocumentUpload) (ragclient.DocumentProjection, error)
	GetDocumentStatus(context.Context, string, string) (ragclient.DocumentStatus, error)
}

// ReindexRAGClient is the optional command capability needed only when an
// already accepted RAG document has reached a terminal indexing failure.
type ReindexRAGClient interface {
	ReindexDocument(context.Context, string, string) (ragclient.DocumentProjection, error)
}

// IdempotentReindexRAGClient is implemented by the HTTP client that can carry
// the browser's retry command key across the Go/RAG boundary. The legacy
// method remains a compatibility fallback for narrow test doubles and older
// clients.
type IdempotentReindexRAGClient interface {
	ReindexDocumentWithKey(context.Context, string, string, string) (ragclient.DocumentProjection, error)
}

type DeletionRAGClient interface {
	DeleteDocument(context.Context, string, string) error
}

// IdempotentDeletionRAGClient carries an explicit delete command key when the
// caller retries after a lost response. The legacy method remains the
// compatibility fallback for background recovery and narrow test doubles.
type IdempotentDeletionRAGClient interface {
	DeleteDocumentWithKey(context.Context, string, string, string) error
}
