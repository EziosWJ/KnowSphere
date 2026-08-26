package ragclient

import (
	"context"
	"encoding/json"
	"io"
	"mime/multipart"
	"net/http"
	"net/textproto"
	"net/url"
	"strings"
	"time"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

// IndexVersion is the accepted RAG document index version projection.
type IndexVersion struct {
	Version    int        `json:"version"`
	Status     string     `json:"status"`
	ChunkCount *int       `json:"chunk_count"`
	CreatedAt  *time.Time `json:"created_at,omitempty"`
}

// IndexJob is the durable RAG indexing task projection.
type IndexJob struct {
	JobID           string       `json:"job_id"`
	DocumentID      string       `json:"document_id"`
	KnowledgeBaseID string       `json:"knowledge_base_id"`
	Status          string       `json:"status"`
	Attempts        int          `json:"attempts"`
	QueuedAt        *time.Time   `json:"queued_at"`
	StartedAt       *time.Time   `json:"started_at"`
	FinishedAt      *time.Time   `json:"finished_at"`
	ErrorCode       string       `json:"error_code,omitempty"`
	ErrorStage      string       `json:"error_stage,omitempty"`
	ErrorMessage    string       `json:"error_message,omitempty"`
	Error           *StatusError `json:"error,omitempty"`
	LeaseExpiresAt  *time.Time   `json:"lease_expires_at,omitempty"`
	LastClaimedBy   *string      `json:"last_claimed_by,omitempty"`
}

// IndexVersionStatus is the latest execution status of one document index
// version returned by the RAG status API.
type IndexVersionStatus struct {
	Version    int        `json:"version"`
	Status     string     `json:"status"`
	ChunkCount *int       `json:"chunk_count"`
	CreatedAt  *time.Time `json:"created_at"`
}

// IndexJobStatus is the durable execution status of one RAG indexing task.
type IndexJobStatus struct {
	JobID           string       `json:"job_id"`
	DocumentID      string       `json:"document_id"`
	KnowledgeBaseID string       `json:"knowledge_base_id"`
	Status          string       `json:"status"`
	Attempts        int          `json:"attempts"`
	QueuedAt        *time.Time   `json:"queued_at"`
	StartedAt       *time.Time   `json:"started_at"`
	FinishedAt      *time.Time   `json:"finished_at"`
	ErrorCode       string       `json:"error_code"`
	ErrorStage      string       `json:"error_stage"`
	ErrorMessage    string       `json:"error_message"`
	Error           *StatusError `json:"error"`
	LeaseExpiresAt  *time.Time   `json:"lease_expires_at"`
	LastClaimedBy   *string      `json:"last_claimed_by"`
}

// StatusError contains only the stable, safe-to-display execution failure.
type StatusError struct {
	Code    string `json:"code"`
	Stage   string `json:"stage"`
	Message string `json:"message"`
}

// DocumentStatus is the RAG execution status queried by Go for projection.
type DocumentStatus struct {
	DocumentID         string             `json:"document_id"`
	KnowledgeBaseID    string             `json:"knowledge_base_id"`
	Filename           string             `json:"filename"`
	MediaType          string             `json:"media_type"`
	ContentHash        string             `json:"content_hash"`
	Status             string             `json:"status"`
	ActiveIndexVersion *int               `json:"active_index_version"`
	ActiveChunkCount   *int               `json:"active_chunk_count"`
	Metadata           map[string]any     `json:"metadata"`
	CreatedAt          time.Time          `json:"created_at"`
	UpdatedAt          time.Time          `json:"updated_at"`
	IndexVersion       IndexVersionStatus `json:"index_version"`
	IndexJob           IndexJobStatus     `json:"index_job"`
}

// DocumentProjection is returned after RAG accepts an upstream document.
type DocumentProjection struct {
	DocumentID         string         `json:"document_id"`
	KnowledgeBaseID    string         `json:"knowledge_base_id"`
	Filename           string         `json:"filename"`
	MediaType          string         `json:"media_type"`
	ContentHash        string         `json:"content_hash"`
	Status             string         `json:"status"`
	ActiveIndexVersion *int           `json:"active_index_version"`
	ActiveChunkCount   *int           `json:"active_chunk_count"`
	Metadata           map[string]any `json:"metadata"`
	CreatedAt          time.Time      `json:"created_at"`
	UpdatedAt          time.Time      `json:"updated_at"`
	IndexVersion       IndexVersion   `json:"index_version"`
	IndexJob           IndexJob       `json:"index_job"`
}

// DocumentUpload describes a streaming multipart command. Reader is consumed
// exactly once by the client and is never materialized into a byte slice.
type DocumentUpload struct {
	KnowledgeBaseID string
	DocumentID      string
	Filename        string
	MediaType       string
	Size            int64
	Reader          io.Reader
	Metadata        string
	IdempotencyKey  string
}

// DeleteDocument removes the RAG execution projection for one upstream
// document. The RAG endpoint is idempotent: a missing projection is treated as
// already cleaned so a lost response can be safely retried by Go.
func (c *Client) DeleteDocument(ctx context.Context, knowledgeBaseID, documentID string) error {
	return c.DeleteDocumentWithKey(ctx, knowledgeBaseID, documentID, "")
}

// DeleteDocumentWithKey carries an explicit delete command key. RAG treats a
// missing projection as already cleaned, so the command remains idempotent
// even when the caller has to retry after a lost response.
func (c *Client) DeleteDocumentWithKey(ctx context.Context, knowledgeBaseID, documentID, idempotencyKey string) error {
	path := "/v1/knowledge-bases/" + url.PathEscape(knowledgeBaseID) + "/documents/" + url.PathEscape(documentID)
	body, statusCode, err := c.doWithHeaders(ctx, http.MethodDelete, path, nil, map[string]string{
		"Idempotency-Key": strings.TrimSpace(idempotencyKey),
	})
	if err != nil {
		return err
	}
	if statusCode == http.StatusNotFound {
		return nil
	}
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return decodeRAGError(body, statusCode)
	}
	return nil
}

// GetDocumentStatus queries one RAG-owned document execution projection.
func (c *Client) GetDocumentStatus(ctx context.Context, knowledgeBaseID, documentID string) (DocumentStatus, error) {
	path := "/v1/knowledge-bases/" + url.PathEscape(knowledgeBaseID) + "/documents/" + url.PathEscape(documentID)
	body, statusCode, err := c.get(ctx, path)
	if err != nil {
		return DocumentStatus{}, err
	}
	value, err := decodeDocumentStatus(body, statusCode)
	if err != nil {
		return DocumentStatus{}, err
	}
	if value.KnowledgeBaseID != knowledgeBaseID || value.DocumentID != documentID {
		return DocumentStatus{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应资源不匹配", Stage: "dependency"}
	}
	return value, nil
}

// GetIndexJobStatus queries one RAG-owned indexing task execution projection.
func (c *Client) GetIndexJobStatus(ctx context.Context, jobID string) (IndexJobStatus, error) {
	body, statusCode, err := c.get(ctx, "/v1/index-jobs/"+url.PathEscape(jobID))
	if err != nil {
		return IndexJobStatus{}, err
	}
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return IndexJobStatus{}, decodeRAGError(body, statusCode)
	}
	var value IndexJobStatus
	if err := json.Unmarshal(body, &value); err != nil || !validIndexJobStatus(value) {
		return IndexJobStatus{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无效", Stage: "dependency"}
	}
	if value.JobID != jobID {
		return IndexJobStatus{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应任务不匹配", Stage: "dependency"}
	}
	return value, nil
}

// ReindexDocument asks RAG to create a new index version and queued job for
// an already accepted document whose prior execution has failed.
func (c *Client) ReindexDocument(ctx context.Context, knowledgeBaseID, documentID string) (DocumentProjection, error) {
	return c.ReindexDocumentWithKey(ctx, knowledgeBaseID, documentID, "")
}

// ReindexDocumentWithKey carries the product retry command's idempotency key
// to RAG. The key is optional for compatibility with background recovery;
// the stable document ID still scopes the execution-side command.
func (c *Client) ReindexDocumentWithKey(ctx context.Context, knowledgeBaseID, documentID, idempotencyKey string) (DocumentProjection, error) {
	if strings.TrimSpace(knowledgeBaseID) == "" || strings.TrimSpace(documentID) == "" {
		return DocumentProjection{}, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 文档重试参数无效", Stage: "request"}
	}
	path := "/v1/knowledge-bases/" + url.PathEscape(knowledgeBaseID) + "/documents/" + url.PathEscape(documentID) + "/reindex"
	body, statusCode, err := c.doWithHeaders(ctx, http.MethodPost, path, nil, map[string]string{
		"Idempotency-Key": strings.TrimSpace(idempotencyKey),
	})
	if err != nil {
		return DocumentProjection{}, err
	}
	value, err := decodeDocumentProjection(body, statusCode)
	if err != nil {
		return DocumentProjection{}, err
	}
	if value.KnowledgeBaseID != knowledgeBaseID || value.DocumentID != documentID {
		return DocumentProjection{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应资源不匹配", Stage: "dependency"}
	}
	return value, nil
}

func validIndexJobStatus(value IndexJobStatus) bool {
	return value.JobID != "" && value.DocumentID != "" && value.KnowledgeBaseID != "" &&
		validExecutionStatus(value.Status) && value.Attempts >= 0
}

// UploadDocument sends the Go-owned document identity and file asset to RAG
// using a streaming multipart request. The file bytes never enter a buffer.
func (c *Client) UploadDocument(ctx context.Context, upload DocumentUpload) (DocumentProjection, error) {
	if strings.TrimSpace(upload.KnowledgeBaseID) == "" || strings.TrimSpace(upload.DocumentID) == "" ||
		strings.TrimSpace(upload.Filename) == "" || upload.Reader == nil {
		return DocumentProjection{}, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 文档上传参数无效", Stage: "request"}
	}

	pipeReader, pipeWriter := io.Pipe()
	multipartWriter := multipart.NewWriter(pipeWriter)
	contentType := multipartWriter.FormDataContentType()
	writeDone := make(chan error, 1)
	go func() {
		writeDone <- writeDocumentMultipart(multipartWriter, pipeWriter, upload)
	}()

	path := "/v1/knowledge-bases/" + url.PathEscape(upload.KnowledgeBaseID) + "/documents"
	endpoint := *c.baseURL
	endpoint.Path = strings.TrimRight(endpoint.Path, "/") + path
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint.String(), pipeReader)
	if err != nil {
		_ = pipeReader.Close()
		select {
		case <-writeDone:
		default:
		}
		return DocumentProjection{}, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 请求无法创建", Stage: "request"}
	}
	request.Header.Set("Accept", "application/json")
	request.Header.Set("Content-Type", contentType)
	request.Header.Set("X-API-Key", c.apiKey)
	if upload.IdempotencyKey != "" {
		request.Header.Set("Idempotency-Key", upload.IdempotencyKey)
	}
	if requestID := platformhttp.RequestIDFromContext(ctx); requestID != "" {
		request.Header.Set(platformhttp.RequestIDHeader, requestID)
	}

	response, err := c.httpClient.Do(request)
	if err != nil {
		_ = pipeReader.Close()
		requestID := platformhttp.RequestIDFromContext(ctx)
		if isTimeoutError(ctx, err) {
			return DocumentProjection{}, &Error{
				Code: "RAG_DEPENDENCY_TIMEOUT", Message: "RAG 服务请求超时", Stage: "dependency",
				Retryable: true, RequestID: requestID,
			}
		}
		return DocumentProjection{}, &Error{
			Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用", Stage: "dependency",
			Retryable: true, RequestID: requestID,
		}
	}
	defer response.Body.Close()
	responseBody, readErr := readResponseBody(response)
	_ = pipeReader.Close()
	if readErr != nil {
		return DocumentProjection{}, &Error{
			StatusCode: response.StatusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无法读取",
			Stage: "dependency", Retryable: true, RequestID: platformhttp.RequestIDFromContext(ctx),
		}
	}
	select {
	case writeErr := <-writeDone:
		if writeErr != nil {
			return DocumentProjection{}, &Error{StatusCode: response.StatusCode, Code: "RAG_REQUEST_FAILED", Message: "RAG 文档上传失败", Stage: "request"}
		}
	default:
		// A server may return before consuming the request body. Closing the
		// pipe above releases the writer; do not wait forever for scheduling or
		// for a caller-provided reader that is itself blocked.
	}
	return decodeDocumentProjection(responseBody, response.StatusCode)
}

func writeDocumentMultipart(writer *multipart.Writer, pipeWriter *io.PipeWriter, upload DocumentUpload) error {
	closeWithError := func(err error) error {
		_ = pipeWriter.CloseWithError(err)
		return err
	}
	if err := writer.WriteField("knowledge_base_id", upload.KnowledgeBaseID); err != nil {
		return closeWithError(err)
	}
	if err := writer.WriteField("document_id", upload.DocumentID); err != nil {
		return closeWithError(err)
	}
	metadata := upload.Metadata
	if strings.TrimSpace(metadata) == "" {
		metadata = "{}"
	}
	if err := writer.WriteField("metadata", metadata); err != nil {
		return closeWithError(err)
	}
	header := make(textproto.MIMEHeader)
	header.Set("Content-Disposition", `form-data; name="file"; filename="`+escapeFilename(upload.Filename)+`"`)
	mediaType := upload.MediaType
	if strings.TrimSpace(mediaType) == "" {
		mediaType = "application/octet-stream"
	}
	header.Set("Content-Type", mediaType)
	part, err := writer.CreatePart(header)
	if err != nil {
		return closeWithError(err)
	}
	if _, err = io.CopyBuffer(part, upload.Reader, make([]byte, 32*1024)); err != nil {
		return closeWithError(err)
	}
	if err := writer.Close(); err != nil {
		return closeWithError(err)
	}
	return pipeWriter.Close()
}

func escapeFilename(value string) string {
	return strings.NewReplacer(`\\`, `\\\\`, `"`, `\\"`, "\r", "", "\n", "").Replace(value)
}

func decodeDocumentProjection(body []byte, statusCode int) (DocumentProjection, error) {
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return DocumentProjection{}, decodeRAGError(body, statusCode)
	}
	var projection DocumentProjection
	if err := json.Unmarshal(body, &projection); err != nil || !validDocumentProjection(projection) {
		return DocumentProjection{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无效", Stage: "dependency"}
	}
	return projection, nil
}

func validDocumentProjection(value DocumentProjection) bool {
	if value.DocumentID == "" || value.KnowledgeBaseID == "" {
		return false
	}
	if value.Status != "" && !validExecutionStatus(value.Status) {
		return false
	}
	if value.IndexVersion.Status != "" && !validExecutionStatus(value.IndexVersion.Status) {
		return false
	}
	if value.IndexJob.Status != "" && !validExecutionStatus(value.IndexJob.Status) {
		return false
	}
	return true
}

func decodeDocumentStatus(body []byte, statusCode int) (DocumentStatus, error) {
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return DocumentStatus{}, decodeRAGError(body, statusCode)
	}
	var value DocumentStatus
	if err := json.Unmarshal(body, &value); err != nil || !validDocumentStatus(value) {
		return DocumentStatus{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无效", Stage: "dependency"}
	}
	return value, nil
}

func validDocumentStatus(value DocumentStatus) bool {
	if value.DocumentID == "" || value.KnowledgeBaseID == "" ||
		!validExecutionStatus(value.Status) || value.IndexVersion.Version < 1 ||
		!validExecutionStatus(value.IndexVersion.Status) ||
		value.IndexJob.JobID == "" || value.IndexJob.DocumentID != value.DocumentID ||
		value.IndexJob.KnowledgeBaseID != value.KnowledgeBaseID ||
		!validExecutionStatus(value.IndexJob.Status) || value.IndexJob.Attempts < 0 {
		return false
	}
	if value.ActiveIndexVersion != nil && *value.ActiveIndexVersion < 1 {
		return false
	}
	if value.ActiveChunkCount != nil && *value.ActiveChunkCount < 1 {
		return false
	}
	if value.IndexVersion.ChunkCount != nil && *value.IndexVersion.ChunkCount < 1 {
		return false
	}
	return true
}

func validExecutionStatus(value string) bool {
	for _, allowed := range executionStatusValues {
		if value == allowed {
			return true
		}
	}
	return false
}

var executionStatusValues = []string{"queued", "running", "succeeded", "failed"}
