package knowledgedocument

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/auth"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

type HandlerService interface {
	Upload(context.Context, audit.Metadata, UploadInput) (*Document, error)
	Retry(context.Context, audit.Metadata, string, string) (*Document, error)
	List(context.Context, string, PageQuery) (Page, error)
	Get(context.Context, string, string) (*Document, error)
	Refresh(context.Context, audit.Metadata, string, string) (*Document, error)
}

type IdempotentRetryHandlerService interface {
	RetryWithKey(context.Context, audit.Metadata, string, string, string) (*Document, error)
}

type DeletionHandlerService interface {
	Delete(context.Context, audit.Metadata, string, string) (*Document, error)
}

type IdempotentDeletionHandlerService interface {
	DeleteWithKey(context.Context, audit.Metadata, string, string, string) (*Document, error)
}

type Handler struct{ service HandlerService }

const maxMultipartRequestBytes = filemgmt.MaxFileSize + (1 << 20)

type apiEnvelope struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    any    `json:"data"`
}

type documentResponseEnvelope struct {
	Code    int      `json:"code"`
	Message string   `json:"message"`
	Data    Document `json:"data"`
}

type documentPageResponseEnvelope struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    Page   `json:"data"`
}

type documentErrorDetail struct {
	Code      string    `json:"code"`
	Stage     string    `json:"stage"`
	Retryable bool      `json:"retryable"`
	RequestID string    `json:"requestId"`
	Document  *Document `json:"document,omitempty"`
}

func NewHandler(service HandlerService) (*Handler, error) {
	if service == nil {
		return nil, errors.New("knowledge document handler service is required")
	}
	return &Handler{service: service}, nil
}

func RegisterRoutes(router gin.IRouter, handler *Handler) {
	router.POST("", handler.upload)
	router.GET("", handler.list)
	router.GET("/:documentID", handler.get)
	router.POST("/:documentID/sync/refresh", handler.refresh)
	router.POST("/:documentID/sync/retry", handler.retry)
	if _, ok := handler.service.(DeletionHandlerService); ok {
		router.DELETE("/:documentID", handler.delete)
	}
}

// upload godoc
// @Summary 上传知识文档
// @Tags 知识文档管理
// @Security BearerAuth
// @Accept multipart/form-data
// @Produce json
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param file formData file true "PDF、DOCX、TXT 或 Markdown 文件"
// @Param metadata formData string false "文档元数据 JSON 对象"
// @Param Idempotency-Key header string false "幂等键"
// @Param X-Request-ID header string false "跨服务请求 ID"
// @Success 201 {object} documentResponseEnvelope
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Failure 413 {object} apiEnvelope
// @Failure 422 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/documents [post]
func (h *Handler) upload(c *gin.Context) {
	if c.Request.ContentLength > maxMultipartRequestBytes {
		platformhttp.WriteError(c, http.StatusRequestEntityTooLarge, http.StatusRequestEntityTooLarge, filemgmt.ErrFileTooLarge.Error(), nil)
		return
	}
	c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, maxMultipartRequestBytes)
	if err := c.Request.ParseMultipartForm(32 << 20); err != nil {
		var maxBytesError *http.MaxBytesError
		if errors.As(err, &maxBytesError) {
			platformhttp.WriteError(c, http.StatusRequestEntityTooLarge, http.StatusRequestEntityTooLarge, filemgmt.ErrFileTooLarge.Error(), nil)
			return
		}
		writeFields(c, map[string]string{"file": "文件不能为空或请求格式错误"})
		return
	}
	header, err := c.FormFile("file")
	if err != nil || header == nil {
		writeFields(c, map[string]string{"file": "文件不能为空"})
		return
	}
	if strings.TrimSpace(c.Param("knowledgeBaseID")) == "" {
		writeFields(c, map[string]string{"knowledgeBaseId": "知识库 ID 不合法"})
		return
	}
	src, err := header.Open()
	if err != nil {
		writeError(c, nil, err)
		return
	}
	defer func() { _ = src.Close() }()
	metadata := strings.TrimSpace(c.PostForm("metadata"))
	if metadata == "" {
		metadata = "{}"
	}
	value, uploadErr := h.service.Upload(c.Request.Context(), auditMetadata(c), UploadInput{
		KnowledgeBaseID: c.Param("knowledgeBaseID"),
		Filename:        header.Filename,
		MediaType:       header.Header.Get("Content-Type"),
		Size:            header.Size,
		Reader:          src,
		Metadata:        metadata,
		IdempotencyKey:  c.GetHeader("Idempotency-Key"),
	})
	if uploadErr != nil {
		writeError(c, value, uploadErr)
		return
	}
	writeSuccess(c, http.StatusCreated, value)
}

// retry godoc
// @Summary 重试知识文档索引提交
// @Tags 知识文档管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param documentID path string true "知识文档 ID"
// @Param Idempotency-Key header string false "重试命令幂等键"
// @Param X-Request-ID header string false "跨服务请求 ID"
// @Success 200 {object} documentResponseEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/documents/{documentID}/sync/retry [post]
func (h *Handler) retry(c *gin.Context) {
	knowledgeBaseID, ok := validKnowledgeBaseID(c)
	if !ok {
		return
	}
	id, ok := validDocumentID(c)
	if !ok {
		return
	}
	metadata := auditMetadata(c)
	var value *Document
	var err error
	if keyed, ok := h.service.(IdempotentRetryHandlerService); ok {
		value, err = keyed.RetryWithKey(c.Request.Context(), metadata, knowledgeBaseID, id, c.GetHeader("Idempotency-Key"))
	} else {
		value, err = h.service.Retry(c.Request.Context(), metadata, knowledgeBaseID, id)
	}
	if err != nil {
		writeError(c, value, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// list godoc
// @Summary 产品知识文档列表
// @Tags 知识文档管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param page query int false "页码"
// @Param pageSize query int false "每页条数"
// @Param X-Request-ID header string false "跨服务请求 ID"
// @Success 200 {object} documentPageResponseEnvelope
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/documents [get]
func (h *Handler) list(c *gin.Context) {
	knowledgeBaseID, ok := validKnowledgeBaseID(c)
	if !ok {
		return
	}
	page := queryInt(c, "page", 1)
	pageSize := queryInt(c, "pageSize", 20)
	if page < 1 || pageSize < 1 || pageSize > 100 {
		writeFields(c, map[string]string{"page": "分页参数不合法"})
		return
	}
	value, err := h.service.List(c.Request.Context(), knowledgeBaseID, PageQuery{Page: page, PageSize: pageSize})
	if err != nil {
		writeError(c, nil, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// get godoc
// @Summary 查看产品知识文档及索引状态
// @Tags 知识文档管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param documentID path string true "知识文档 ID"
// @Param X-Request-ID header string false "跨服务请求 ID"
// @Success 200 {object} documentResponseEnvelope
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/documents/{documentID} [get]
func (h *Handler) get(c *gin.Context) {
	knowledgeBaseID, ok := validKnowledgeBaseID(c)
	if !ok {
		return
	}
	documentID, ok := validDocumentID(c)
	if !ok {
		return
	}
	value, err := h.service.Get(c.Request.Context(), knowledgeBaseID, documentID)
	if err != nil {
		writeError(c, nil, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// refresh godoc
// @Summary 刷新知识文档索引状态投影
// @Tags 知识文档管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param documentID path string true "知识文档 ID"
// @Param X-Request-ID header string false "跨服务请求 ID"
// @Success 200 {object} documentResponseEnvelope
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/documents/{documentID}/sync/refresh [post]
func (h *Handler) refresh(c *gin.Context) {
	knowledgeBaseID, ok := validKnowledgeBaseID(c)
	if !ok {
		return
	}
	documentID, ok := validDocumentID(c)
	if !ok {
		return
	}
	value, err := h.service.Refresh(c.Request.Context(), auditMetadata(c), knowledgeBaseID, documentID)
	if err != nil {
		writeError(c, value, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// delete godoc
// @Summary 删除知识文档
// @Tags 知识文档管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param documentID path string true "知识文档 ID"
// @Param Idempotency-Key header string false "删除命令幂等键"
// @Param X-Request-ID header string false "跨服务请求 ID"
// @Success 204
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/documents/{documentID} [delete]
func (h *Handler) delete(c *gin.Context) {
	knowledgeBaseID, ok := validKnowledgeBaseID(c)
	if !ok {
		return
	}
	documentID, ok := validDocumentID(c)
	if !ok {
		return
	}
	service, ok := h.service.(DeletionHandlerService)
	if !ok {
		platformhttp.WriteError(c, http.StatusInternalServerError, platformhttp.CodeInternalError, "系统错误", nil)
		return
	}
	metadata := auditMetadata(c)
	var value *Document
	var err error
	if keyed, ok := h.service.(IdempotentDeletionHandlerService); ok {
		value, err = keyed.DeleteWithKey(c.Request.Context(), metadata, knowledgeBaseID, documentID, c.GetHeader("Idempotency-Key"))
	} else {
		value, err = service.Delete(c.Request.Context(), metadata, knowledgeBaseID, documentID)
	}
	if err != nil {
		writeError(c, value, err)
		return
	}
	c.Status(http.StatusNoContent)
}

func validKnowledgeBaseID(c *gin.Context) (string, bool) {
	id := strings.TrimSpace(c.Param("knowledgeBaseID"))
	if !strings.HasPrefix(id, "kb_") || len(id) <= len("kb_") || len(id) > 64 {
		writeFields(c, map[string]string{"knowledgeBaseId": "知识库 ID 不合法"})
		return "", false
	}
	return id, true
}

func validDocumentID(c *gin.Context) (string, bool) {
	id := strings.TrimSpace(c.Param("documentID"))
	if !strings.HasPrefix(id, "doc_") || len(id) <= len("doc_") || len(id) > 64 {
		writeFields(c, map[string]string{"documentId": "知识文档 ID 不合法"})
		return "", false
	}
	return id, true
}

func queryInt(c *gin.Context, key string, fallback int) int {
	value := c.Query(key)
	if value == "" {
		return fallback
	}
	parsed, err := strconv.Atoi(value)
	if err != nil {
		return 0
	}
	return parsed
}

func auditMetadata(c *gin.Context) audit.Metadata {
	principal, _ := auth.PrincipalFromContext(c.Request.Context())
	meta, _ := platformhttp.RequestMetaFromContext(c.Request.Context())
	return audit.Metadata{
		ActorID: principal.UserID, RequestID: meta.RequestID, ClientIP: meta.ClientIP,
		UserAgent: c.Request.UserAgent(), RequestMethod: c.Request.Method, RequestURL: c.Request.URL.RequestURI(),
	}
}

func writeSuccess(c *gin.Context, statusCode int, value any) {
	c.JSON(statusCode, platformhttp.Success(value))
}

func writeFields(c *gin.Context, fields map[string]string) {
	platformhttp.WriteError(c, http.StatusBadRequest, platformhttp.CodeBadRequest, "参数错误", fields)
}

func writeError(c *gin.Context, value any, err error) {
	var syncErr *SyncOperationError
	switch {
	case errors.As(err, &syncErr):
		statusCode := syncErr.HTTPStatus
		if statusCode == 0 {
			statusCode = http.StatusBadGateway
		}
		requestID := syncErr.RequestID
		if requestID == "" {
			requestID = platformhttp.RequestIDFromContext(c.Request.Context())
		}
		var document *Document
		if typed, ok := value.(*Document); ok {
			document = typed
		}
		platformhttp.WriteError(c, statusCode, statusCode, syncErr.Message, documentErrorDetail{
			Code: syncErr.Code, Stage: syncErr.Stage, Retryable: syncErr.Retryable,
			RequestID: requestID, Document: document,
		})
	case errors.Is(err, ErrKnowledgeBaseNotFound), errors.Is(err, ErrNotFound):
		platformhttp.WriteError(c, http.StatusNotFound, platformhttp.CodeNotFound, err.Error(), value)
	case errors.Is(err, ErrConflict):
		platformhttp.WriteError(c, http.StatusConflict, http.StatusConflict, err.Error(), value)
	case errors.Is(err, ErrInvalid), errors.Is(err, filemgmt.ErrFileEmpty), errors.Is(err, filemgmt.ErrFileSizeMismatch):
		platformhttp.WriteError(c, http.StatusBadRequest, platformhttp.CodeBadRequest, err.Error(), value)
	case errors.Is(err, filemgmt.ErrFileTooLarge):
		platformhttp.WriteError(c, http.StatusRequestEntityTooLarge, http.StatusRequestEntityTooLarge, err.Error(), value)
	default:
		platformhttp.WriteError(c, http.StatusInternalServerError, platformhttp.CodeInternalError, "系统错误", value)
	}
}
