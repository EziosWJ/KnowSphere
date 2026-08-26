package knowledgedocument

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"path/filepath"
	"strings"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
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
	return s.retry(ctx, metadata, knowledgeBaseID, documentID, "")
}

// RetryWithKey keeps the pending upload key or an explicit failed-reindex key
// stable when a browser command is repeated after a lost response.
func (s *Service) RetryWithKey(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID, idempotencyKey string,
) (*Document, error) {
	key := strings.TrimSpace(idempotencyKey)
	if len(key) > maxIdempotencyKeyLength {
		return nil, ErrInvalid
	}
	return s.retry(ctx, metadata, knowledgeBaseID, documentID, key)
}

func (s *Service) retry(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID, idempotencyKey string,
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
	if !isProductStatus(document.Status) {
		return document, documentStateError(ctx, "KNOWLEDGE_DOCUMENT_STATE_UNKNOWN", "product_lifecycle", "知识文档产品状态未知", false, http.StatusInternalServerError)
	}
	if document.Status != ProductStatusActive {
		return document, documentCommandError(ctx, "retry", "知识文档当前不允许重试")
	}
	if !isIndexStatus(document.IndexStatus) {
		return document, documentStateError(ctx, "KNOWLEDGE_DOCUMENT_INDEX_STATE_UNKNOWN", "execution_state", "知识文档索引状态未知", false, http.StatusInternalServerError)
	}
	switch document.IndexStatus {
	case IndexStatusPending:
		return s.submit(ctx, metadata, *document)
	case IndexStatusFailed:
		return s.reindex(ctx, metadata, *document, idempotencyKey)
	default:
		return document, documentCommandError(ctx, "retry", "当前索引状态不允许重试")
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
	page, err := s.store.Page(ctx, knowledgeBaseID, query)
	if err != nil {
		return Page{}, err
	}
	for _, document := range page.Records {
		if stateErr := validateDocumentState(ctx, document); stateErr != nil {
			return Page{}, stateErr
		}
	}
	return page, nil
}

func (s *Service) Get(ctx context.Context, knowledgeBaseID, documentID string) (*Document, error) {
	if strings.TrimSpace(knowledgeBaseID) == "" || strings.TrimSpace(documentID) == "" {
		return nil, ErrInvalid
	}
	document, err := s.store.FindInKnowledgeBase(ctx, knowledgeBaseID, documentID)
	if err != nil || document == nil {
		return document, err
	}
	if stateErr := validateDocumentState(ctx, *document); stateErr != nil {
		return document, stateErr
	}
	return document, nil
}

// Delete drives the recoverable product lifecycle. The deleting marker is
// durable before any RAG call; a failed or timed-out dependency therefore
// leaves the document and its file locator available for the reconciler. Only
// after RAG and the one-to-one file metadata cleanup succeed is deleted
// persisted and audited.
func (s *Service) Delete(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID string,
) (*Document, error) {
	return s.delete(ctx, metadata, knowledgeBaseID, documentID, "")
}

// DeleteWithKey keeps the delete command idempotency key across the Go/RAG
// boundary. The lifecycle transition itself is already retry-safe; the key
// also makes the dependency command identity explicit.
func (s *Service) DeleteWithKey(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID, idempotencyKey string,
) (*Document, error) {
	key := strings.TrimSpace(idempotencyKey)
	if len(key) > maxIdempotencyKeyLength {
		return nil, ErrInvalid
	}
	return s.delete(ctx, metadata, knowledgeBaseID, documentID, key)
}

func (s *Service) delete(
	ctx context.Context, metadata audit.Metadata, knowledgeBaseID, documentID, idempotencyKey string,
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
	if !isProductStatus(document.Status) {
		return document, documentStateError(ctx, "KNOWLEDGE_DOCUMENT_STATE_UNKNOWN", "product_lifecycle", "知识文档产品状态未知", false, http.StatusInternalServerError)
	}
	if document.Status == ProductStatusDeleted {
		return document, nil
	}
	if document.Status != ProductStatusActive && document.Status != ProductStatusDeleting {
		return document, documentCommandError(ctx, "delete", "知识文档当前不允许删除")
	}
	marked, err := deletionStore.MarkDeleting(ctx, knowledgeBaseID, documentID)
	if err != nil {
		return nil, err
	}
	if marked == nil {
		return nil, ErrNotFound
	}
	if stateErr := validateProductState(ctx, *marked); stateErr != nil {
		return marked, stateErr
	}
	if marked.Status == ProductStatusDeleted {
		return marked, nil
	}
	deletionRAG, ok := s.rag.(DeletionRAGClient)
	if !ok {
		return marked, errors.New("knowledge document deletion RAG client is unavailable")
	}
	var deleteErr error
	if keyed, ok := s.rag.(IdempotentDeletionRAGClient); ok {
		deleteErr = keyed.DeleteDocumentWithKey(ctx, knowledgeBaseID, documentID, idempotencyKey)
	} else {
		deleteErr = deletionRAG.DeleteDocument(ctx, knowledgeBaseID, documentID)
	}
	if deleteErr != nil {
		failure := syncFailure(deleteErr)
		failure.Stage = "delete"
		return marked, &SyncOperationError{
			HTTPStatus: syncHTTPStatus(failure.Code),
			Code:       failure.Code,
			Message:    failure.Message,
			Stage:      failure.Stage,
			Retryable:  failure.Retryable,
			RequestID:  requestIDForError(ctx, deleteErr),
			Cause:      deleteErr,
		}
	}
	if fileErr := s.files.Delete(ctx, metadata, marked.FileID); fileErr != nil && !errors.Is(fileErr, filemgmt.ErrNotFound) {
		return marked, &SyncOperationError{
			HTTPStatus: http.StatusBadGateway,
			Code:       "KNOWLEDGE_DOCUMENT_FILE_CLEANUP_FAILED",
			Message:    "知识文档文件清理失败",
			Stage:      "delete",
			Retryable:  true,
			RequestID:  requestIDForError(ctx, fileErr),
			Cause:      fileErr,
		}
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
	if !isProductStatus(document.Status) {
		return document, documentStateError(ctx, "KNOWLEDGE_DOCUMENT_STATE_UNKNOWN", "product_lifecycle", "知识文档产品状态未知", false, http.StatusInternalServerError)
	}
	if document.Status != ProductStatusActive {
		return document, documentCommandError(ctx, "refresh", "知识文档当前不允许刷新")
	}
	if !isIndexStatus(document.IndexStatus) {
		return document, documentStateError(ctx, "KNOWLEDGE_DOCUMENT_INDEX_STATE_UNKNOWN", "execution_state", "知识文档索引状态未知", false, http.StatusInternalServerError)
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
			Retryable:  failure.Retryable,
			RequestID:  requestIDForError(ctx, err),
			Cause:      err,
		}
	}
	if stateErr := validateRAGStatus(ctx, projection); stateErr != nil {
		return document, stateErr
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
	if stateErr := validateRAGProjection(ctx, projection); stateErr != nil {
		return &document, stateErr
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

func (s *Service) reindex(ctx context.Context, metadata audit.Metadata, document Document, idempotencyKey string) (*Document, error) {
	reindexer, ok := s.rag.(ReindexRAGClient)
	if !ok {
		return &document, errors.New("knowledge document reindex RAG client is unavailable")
	}
	var projection ragclient.DocumentProjection
	var err error
	if keyed, ok := s.rag.(IdempotentReindexRAGClient); ok {
		projection, err = keyed.ReindexDocumentWithKey(ctx, document.KnowledgeBaseID, document.DocumentID, idempotencyKey)
	} else {
		projection, err = reindexer.ReindexDocument(ctx, document.KnowledgeBaseID, document.DocumentID)
	}
	if err != nil {
		failure := syncFailure(err)
		return &document, &SyncOperationError{
			HTTPStatus: syncHTTPStatus(failure.Code),
			Code:       failure.Code,
			Message:    failure.Message,
			Stage:      failure.Stage,
			Retryable:  failure.Retryable,
			RequestID:  requestIDForError(ctx, err),
			Cause:      err,
		}
	}
	if stateErr := validateRAGProjection(ctx, projection); stateErr != nil {
		return &document, stateErr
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
		Retryable:  failure.Retryable,
		RequestID:  requestIDForError(ctx, cause),
		Cause:      cause,
	}
}

func requestID(ctx context.Context) string {
	return platformhttp.RequestIDFromContext(ctx)
}

func requestIDForError(ctx context.Context, err error) string {
	var ragErr *ragclient.Error
	if errors.As(err, &ragErr) && ragErr.RequestID != "" {
		return ragErr.RequestID
	}
	return requestID(ctx)
}

func documentCommandError(ctx context.Context, command, message string) *SyncOperationError {
	return &SyncOperationError{
		HTTPStatus: http.StatusConflict,
		Code:       "KNOWLEDGE_DOCUMENT_COMMAND_NOT_ALLOWED",
		Message:    message,
		Stage:      "command:" + command,
		RequestID:  requestID(ctx),
	}
}

func documentStateError(
	ctx context.Context,
	code, stage, message string,
	retryable bool,
	status int,
) *SyncOperationError {
	return &SyncOperationError{
		HTTPStatus: status,
		Code:       code,
		Message:    message,
		Stage:      stage,
		Retryable:  retryable,
		RequestID:  requestID(ctx),
	}
}

func validateDocumentState(ctx context.Context, document Document) *SyncOperationError {
	if stateErr := validateProductState(ctx, document); stateErr != nil {
		return stateErr
	}
	if !isIndexStatus(document.IndexStatus) {
		return documentStateError(
			ctx,
			"KNOWLEDGE_DOCUMENT_INDEX_STATE_UNKNOWN",
			"execution_state",
			"知识文档索引状态未知",
			false,
			http.StatusInternalServerError,
		)
	}
	return nil
}

func validateProductState(ctx context.Context, document Document) *SyncOperationError {
	if !isProductStatus(document.Status) {
		return documentStateError(
			ctx,
			"KNOWLEDGE_DOCUMENT_STATE_UNKNOWN",
			"product_lifecycle",
			"知识文档产品状态未知",
			false,
			http.StatusInternalServerError,
		)
	}
	return nil
}

func validateRAGProjection(ctx context.Context, projection ragclient.DocumentProjection) *SyncOperationError {
	for _, status := range []string{projection.Status, projection.IndexVersion.Status, projection.IndexJob.Status} {
		if status != "" && !isIndexStatus(status) {
			return documentStateError(
				ctx,
				"KNOWLEDGE_DOCUMENT_INDEX_STATE_UNKNOWN",
				"execution_state",
				"RAG 返回的知识文档索引状态未知",
				false,
				http.StatusBadGateway,
			)
		}
	}
	return nil
}

func validateRAGStatus(ctx context.Context, projection ragclient.DocumentStatus) *SyncOperationError {
	for _, status := range []string{projection.Status, projection.IndexVersion.Status, projection.IndexJob.Status} {
		if status != "" && !isIndexStatus(status) {
			return documentStateError(
				ctx,
				"KNOWLEDGE_DOCUMENT_INDEX_STATE_UNKNOWN",
				"execution_state",
				"RAG 返回的知识文档索引状态未知",
				false,
				http.StatusBadGateway,
			)
		}
	}
	return nil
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
		return SyncFailure{Stage: stage, Code: code, Message: message, Retryable: ragErr.Retryable}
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
