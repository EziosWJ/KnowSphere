package knowledgedocument

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

const (
	maxIdempotencyKeyLength = 128
	documentBusinessModule  = "knowledge_document"
)

var supportedMediaTypes = map[string]string{
	".pdf":      "application/pdf",
	".docx":     "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
	".txt":      "text/plain",
	".md":       "text/markdown",
	".markdown": "text/markdown",
}

type Service struct {
	store Store
	files FileGateway
	rag   RAGClient
	now   func() time.Time
}

func NewService(store Store, files FileGateway, rag RAGClient) (*Service, error) {
	if store == nil {
		return nil, errors.New("knowledge document store is required")
	}
	if files == nil {
		return nil, errors.New("knowledge document file gateway is required")
	}
	if rag == nil {
		return nil, errors.New("knowledge document RAG client is required")
	}
	return &Service{store: store, files: files, rag: rag, now: time.Now}, nil
}

func (s *Service) Upload(ctx context.Context, metadata audit.Metadata, input UploadInput) (*Document, error) {
	input, err := normalizeUpload(input)
	if err != nil {
		return nil, err
	}
	kb, err := s.store.FindKnowledgeBase(ctx, input.KnowledgeBaseID)
	if err != nil {
		return nil, err
	}
	if kb == nil || kb.KnowledgeBaseID != input.KnowledgeBaseID || kb.Status != knowledgebase.ProductStatusActive {
		return nil, ErrKnowledgeBaseNotFound
	}

	documentID, err := knowledgebase.NewPrefixedULID("doc_")
	if err != nil {
		return nil, err
	}
	if input.IdempotencyKey == "" {
		input.IdempotencyKey = documentID
	}
	file, err := s.files.UploadReader(
		ctx, metadata, input.Filename, input.MediaType, input.Size, input.Reader,
		documentBusinessModule, "知识文档原始文件",
	)
	if err != nil {
		return nil, err
	}
	now := s.now().UTC()
	document := Document{
		DocumentID:      documentID,
		KnowledgeBaseID: input.KnowledgeBaseID,
		FileID:          file.ID,
		OriginalName:    input.Filename,
		MimeType:        firstNonEmpty(file.MimeType, input.MediaType),
		FileSize:        file.FileSize,
		FileMD5:         file.FileMD5,
		Status:          ProductStatusActive,
		IndexStatus:     IndexStatusPending,
		IdempotencyKey:  input.IdempotencyKey,
		Metadata:        input.Metadata,
		CreatedAt:       now,
		UpdatedAt:       now,
	}
	if input.IdempotencyKey != "" {
		existing, findErr := s.store.FindByIdempotencyKey(ctx, input.KnowledgeBaseID, input.IdempotencyKey)
		if findErr != nil && !errors.Is(findErr, ErrNotFound) {
			return s.discardAsset(ctx, metadata, file.ID, findErr)
		}
		if existing != nil {
			if !equivalentUpload(*existing, document) {
				return s.discardAsset(ctx, metadata, file.ID, ErrConflict)
			}
			if cleanupErr := s.discardFile(ctx, metadata, file.ID); cleanupErr != nil {
				return nil, cleanupErr
			}
			return existing, nil
		}
	}
	created, err := s.store.CreatePending(ctx, document)
	if err != nil {
		if errors.Is(err, ErrConflict) {
			existing, findErr := s.store.FindByIdempotencyKey(ctx, input.KnowledgeBaseID, input.IdempotencyKey)
			if findErr == nil && existing != nil && equivalentUpload(*existing, document) {
				if cleanupErr := s.discardFile(ctx, metadata, file.ID); cleanupErr != nil {
					return nil, cleanupErr
				}
				return existing, nil
			}
		}
		return s.discardAsset(ctx, metadata, file.ID, err)
	}
	return s.submit(ctx, metadata, created)
}

func (s *Service) discardFile(ctx context.Context, metadata audit.Metadata, fileID int64) error {
	return s.files.Delete(ctx, metadata, fileID)
}

func (s *Service) discardAsset(ctx context.Context, metadata audit.Metadata, fileID int64, cause error) (*Document, error) {
	if cleanupErr := s.discardFile(ctx, metadata, fileID); cleanupErr != nil {
		return nil, cleanupErr
	}
	return nil, cause
}

func (s *Service) Retry(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID string,
) (*Document, error) {
	document, err := s.store.FindInKnowledgeBase(
		ctx, strings.TrimSpace(knowledgeBaseID), strings.TrimSpace(documentID),
	)
	if err != nil {
		return nil, err
	}
	if document == nil {
		return nil, ErrNotFound
	}
	switch document.IndexStatus {
	case IndexStatusPending:
		return s.submit(ctx, metadata, *document)
	case IndexStatusFailed:
		return s.reindex(ctx, metadata, *document)
	default:
		return document, nil
	}
}

func (s *Service) List(ctx context.Context, knowledgeBaseID string, query PageQuery) (Page, error) {
	if strings.TrimSpace(knowledgeBaseID) == "" {
		return Page{}, ErrInvalid
	}
	if query.Page < 1 {
		query.Page = 1
	}
	if query.PageSize < 1 {
		query.PageSize = 20
	}
	if query.PageSize > 100 {
		query.PageSize = 100
	}
	return s.store.Page(ctx, knowledgeBaseID, query)
}

func (s *Service) Get(ctx context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	if strings.TrimSpace(knowledgeBaseID) == "" || strings.TrimSpace(documentID) == "" {
		return nil, ErrInvalid
	}
	return s.store.FindInKnowledgeBase(ctx, knowledgeBaseID, documentID)
}

// Delete drives the recoverable product lifecycle. The deleting marker is
// durable before any RAG call; a failed or timed-out dependency therefore
// leaves the document and its file locator available for the reconciler. Only
// after RAG and the one-to-one file metadata cleanup succeed is deleted
// persisted and audited.
func (s *Service) Delete(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID string,
) (*Document, error) {
	knowledgeBaseID = strings.TrimSpace(knowledgeBaseID)
	documentID = strings.TrimSpace(documentID)
	if knowledgeBaseID == "" || documentID == "" {
		return nil, ErrInvalid
	}
	deletionStore, ok := s.store.(DeletionStore)
	if !ok {
		return nil, errors.New("knowledge document deletion store is unavailable")
	}
	document, err := deletionStore.FindForDelete(ctx, knowledgeBaseID, documentID)
	if err != nil {
		return nil, err
	}
	if document == nil {
		return nil, ErrNotFound
	}
	if document.Status == ProductStatusDeleted {
		return document, nil
	}
	marked, err := deletionStore.MarkDeleting(ctx, knowledgeBaseID, documentID)
	if err != nil {
		return nil, err
	}
	if marked == nil {
		return nil, ErrNotFound
	}
	if marked.Status == ProductStatusDeleted {
		return marked, nil
	}
	deletionRAG, ok := s.rag.(DeletionRAGClient)
	if !ok {
		return marked, errors.New("knowledge document deletion RAG client is unavailable")
	}
	if err := deletionRAG.DeleteDocument(ctx, knowledgeBaseID, documentID); err != nil {
		failure := syncFailure(err)
		failure.Stage = "delete"
		return marked, &SyncOperationError{
			HTTPStatus: syncHTTPStatus(failure.Code),
			Code:       failure.Code,
			Message:    failure.Message,
			Stage:      failure.Stage,
			Cause:      err,
		}
	}
	if err := s.files.Delete(ctx, metadata, marked.FileID); err != nil && !errors.Is(err, filemgmt.ErrNotFound) {
		return marked, err
	}
	event := audit.Event{
		Action: "knowledge_document.delete", Resource: "knowledge_document", ResourceID: 0,
		Summary: "删除知识文档", Metadata: metadata,
	}
	return deletionStore.MarkDeleted(ctx, documentID, event)
}

func (s *Service) Refresh(
	ctx context.Context, _ audit.Metadata, knowledgeBaseID, documentID string,
) (*Document, error) {
	knowledgeBaseID = strings.TrimSpace(knowledgeBaseID)
	documentID = strings.TrimSpace(documentID)
	document, err := s.store.FindInKnowledgeBase(ctx, knowledgeBaseID, documentID)
	if err != nil {
		return nil, err
	}
	if document == nil {
		return nil, ErrNotFound
	}
	projection, err := s.rag.GetDocumentStatus(ctx, knowledgeBaseID, documentID)
	refreshedAt := s.now().UTC()
	if err != nil {
		failure := refreshFailure(err)
		value, markErr := s.store.MarkRefreshFailure(context.WithoutCancel(ctx), documentID, failure, refreshedAt)
		if markErr != nil {
			return nil, markErr
		}
		return value, &SyncOperationError{
			HTTPStatus: 502,
			Code:       failure.Code,
			Message:    failure.Message,
			Stage:      failure.Stage,
			Cause:      err,
		}
	}
	return s.store.MarkRefreshed(ctx, documentID, projection, refreshedAt)
}

func (s *Service) submit(ctx context.Context, metadata audit.Metadata, document Document) (*Document, error) {
	resource, err := s.files.Open(ctx, document.FileID, false)
	if err != nil {
		return s.markPending(ctx, document.DocumentID, err)
	}
	defer func() { _ = resource.Reader.Close() }()

	projection, err := s.rag.UploadDocument(ctx, ragclient.DocumentUpload{
		KnowledgeBaseID: document.KnowledgeBaseID,
		DocumentID:      document.DocumentID,
		Filename:        document.OriginalName,
		MediaType:       document.MimeType,
		Size:            document.FileSize,
		Reader:          resource.Reader,
		Metadata:        firstNonEmpty(document.Metadata, "{}"),
		IdempotencyKey:  document.IdempotencyKey,
	})
	if err != nil {
		return s.markPending(ctx, document.DocumentID, err)
	}
	event := audit.Event{
		Action: "knowledge_document.upload", Resource: "knowledge_document", Summary: "上传知识文档",
		Metadata: metadata,
	}
	accepted, err := s.store.MarkAccepted(ctx, document.DocumentID, projection, event)
	if err != nil {
		return nil, err
	}
	return accepted, nil
}

func (s *Service) reindex(ctx context.Context, metadata audit.Metadata, document Document) (*Document, error) {
	reindexer, ok := s.rag.(ReindexRAGClient)
	if !ok {
		return &document, errors.New("knowledge document reindex RAG client is unavailable")
	}
	projection, err := reindexer.ReindexDocument(ctx, document.KnowledgeBaseID, document.DocumentID)
	if err != nil {
		failure := syncFailure(err)
		return &document, &SyncOperationError{
			HTTPStatus: syncHTTPStatus(failure.Code),
			Code:       failure.Code,
			Message:    failure.Message,
			Stage:      failure.Stage,
			Cause:      err,
		}
	}
	event := audit.Event{
		Action: "knowledge_document.upload", Resource: "knowledge_document", Summary: "上传知识文档",
		Metadata: metadata,
	}
	return s.store.MarkAccepted(ctx, document.DocumentID, projection, event)
}

func (s *Service) markPending(ctx context.Context, documentID string, cause error) (*Document, error) {
	failure := syncFailure(cause)
	value, err := s.store.MarkPending(context.WithoutCancel(ctx), documentID, failure)
	if err != nil {
		return nil, err
	}
	return value, &SyncOperationError{
		HTTPStatus: syncHTTPStatus(failure.Code),
		Code:       failure.Code,
		Message:    failure.Message,
		Stage:      failure.Stage,
		Cause:      cause,
	}
}

func normalizeUpload(input UploadInput) (UploadInput, error) {
	input.KnowledgeBaseID = strings.TrimSpace(input.KnowledgeBaseID)
	if !strings.HasPrefix(input.KnowledgeBaseID, "kb_") || len(input.KnowledgeBaseID) <= len("kb_") || len(input.KnowledgeBaseID) > 64 {
		return UploadInput{}, ErrInvalid
	}
	input.Filename = filepath.Base(strings.ReplaceAll(strings.TrimSpace(input.Filename), "\\", "/"))
	if input.Filename == "." || input.Filename == "" || len([]rune(input.Filename)) > 255 {
		return UploadInput{}, ErrInvalid
	}
	extension := strings.ToLower(filepath.Ext(input.Filename))
	mediaType, ok := supportedMediaTypes[extension]
	if !ok {
		return UploadInput{}, ErrInvalid
	}
	if strings.TrimSpace(input.MediaType) == "" {
		input.MediaType = mediaType
	}
	if input.MediaType != mediaType {
		return UploadInput{}, ErrInvalid
	}
	if input.Reader == nil || input.Size <= 0 {
		return UploadInput{}, filemgmt.ErrFileEmpty
	}
	if input.Size > filemgmt.MaxFileSize {
		return UploadInput{}, filemgmt.ErrFileTooLarge
	}
	if input.Metadata != "" {
		var metadata map[string]any
		if err := json.Unmarshal([]byte(input.Metadata), &metadata); err != nil || metadata == nil {
			return UploadInput{}, ErrInvalid
		}
	}
	input.IdempotencyKey = strings.TrimSpace(input.IdempotencyKey)
	if len(input.IdempotencyKey) > maxIdempotencyKeyLength {
		return UploadInput{}, ErrInvalid
	}
	return input, nil
}

func syncFailure(err error) SyncFailure {
	var ragErr *ragclient.Error
	if errors.As(err, &ragErr) {
		code, message, stage := ragErr.Code, ragErr.Message, ragErr.Stage
		if code == "" {
			code = "RAG_DEPENDENCY_ERROR"
		}
		if message == "" {
			message = "RAG 请求失败"
		}
		if stage == "" {
			stage = "dependency"
		}
		return SyncFailure{Stage: stage, Code: code, Message: message}
	}
	return SyncFailure{Stage: "dependency", Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 请求失败"}
}

func refreshFailure(err error) SyncFailure {
	failure := syncFailure(err)
	if failure.Stage == "dependency" || failure.Stage == "" {
		failure.Stage = "refresh"
	}
	return failure
}

func syncHTTPStatus(code string) int {
	switch code {
	case "UNSUPPORTED_DOCUMENT", "VALIDATION_ERROR":
		return 422
	case "DOCUMENT_TOO_LARGE":
		return 413
	default:
		return 502
	}
}

func firstNonEmpty(values ...string) string {
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			return value
		}
	}
	return ""
}

func equivalentUpload(existing, requested Document) bool {
	return existing.KnowledgeBaseID == requested.KnowledgeBaseID &&
		existing.IdempotencyKey == requested.IdempotencyKey &&
		existing.OriginalName == requested.OriginalName &&
		existing.MimeType == requested.MimeType &&
		existing.FileSize == requested.FileSize &&
		existing.FileMD5 == requested.FileMD5 &&
		existing.Metadata == requested.Metadata
}
