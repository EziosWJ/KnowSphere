package knowledgebase

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/auth"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

type HandlerService interface {
	Create(context.Context, AuditMetadata, CreateInput) (*KnowledgeBase, error)
	List(context.Context, PageQuery) (Page, error)
	Get(context.Context, string) (*KnowledgeBase, error)
	Update(context.Context, AuditMetadata, string, CreateInput) (*KnowledgeBase, error)
	Retry(context.Context, AuditMetadata, string) (*KnowledgeBase, error)
}

type DeletionHandlerService interface {
	Delete(context.Context, AuditMetadata, string) (*KnowledgeBase, error)
}

type Handler struct{ service HandlerService }

// apiEnvelope documents the stable platform response wrapper for Swaggo.
type apiEnvelope struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    any    `json:"data"`
}

func NewHandler(service HandlerService) (*Handler, error) {
	if service == nil {
		return nil, errors.New("knowledge base handler service is required")
	}
	return &Handler{service: service}, nil
}

// RegisterRoutes registers product knowledge-base routes on an authenticated
// and ADMIN-authorized router group.
func RegisterRoutes(router gin.IRouter, handler *Handler) {
	router.POST("", handler.create)
	router.GET("", handler.list)
	router.GET("/:knowledgeBaseID", handler.get)
	router.PUT("/:knowledgeBaseID", handler.update)
	router.POST("/:knowledgeBaseID/sync/retry", handler.retry)
	if _, ok := handler.service.(DeletionHandlerService); ok {
		router.DELETE("/:knowledgeBaseID", handler.delete)
	}
}

type request struct {
	Name              string  `json:"name"`
	Description       *string `json:"description"`
	RAGProfileID      string  `json:"ragProfileId"`
	RAGProfileVersion int     `json:"ragProfileVersion"`
}

func (r request) input() CreateInput {
	return CreateInput{
		Name: r.Name, Description: r.Description,
		RAGProfileID: r.RAGProfileID, RAGProfileVersion: r.RAGProfileVersion,
	}
}

// create godoc
// @Summary 创建产品知识库
// @Tags 知识库管理
// @Security BearerAuth
// @Param request body request true "知识库"
// @Success 201 {object} apiEnvelope
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 409 {object} apiEnvelope
// @Failure 422 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases [post]
func (h *Handler) create(c *gin.Context) {
	var body request
	if !bindJSON(c, &body) {
		return
	}
	value, err := h.service.Create(c.Request.Context(), auditMetadata(c), body.input())
	if err != nil {
		writeError(c, value, err)
		return
	}
	writeSuccess(c, http.StatusCreated, value)
}

// list godoc
// @Summary 产品知识库列表
// @Tags 知识库管理
// @Security BearerAuth
// @Param page query int false "页码"
// @Param pageSize query int false "每页条数"
// @Success 200 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Router /api/v1/knowledge-bases [get]
func (h *Handler) list(c *gin.Context) {
	page := queryInt(c, "page", 1)
	pageSize := queryInt(c, "pageSize", 20)
	if c.Query("limit") != "" {
		pageSize = queryInt(c, "limit", pageSize)
	}
	if c.Query("offset") != "" {
		offset := queryInt(c, "offset", 0)
		if offset < 0 || pageSize < 1 {
			writeFields(c, map[string]string{"page": "分页参数不合法"})
			return
		}
		page = offset/pageSize + 1
	}
	if page < 1 || pageSize < 1 || pageSize > 100 {
		writeFields(c, map[string]string{"page": "分页参数不合法"})
		return
	}
	value, err := h.service.List(c.Request.Context(), PageQuery{Page: page, PageSize: pageSize})
	if err != nil {
		writeError(c, nil, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// get godoc
// @Summary 查看产品知识库
// @Tags 知识库管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Success 200 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID} [get]
func (h *Handler) get(c *gin.Context) {
	id, ok := validID(c)
	if !ok {
		return
	}
	value, err := h.service.Get(c.Request.Context(), id)
	if err != nil {
		writeError(c, nil, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// update godoc
// @Summary 更新产品知识库
// @Tags 知识库管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Param request body request true "知识库"
// @Success 200 {object} apiEnvelope
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 409 {object} apiEnvelope
// @Failure 422 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID} [put]
func (h *Handler) update(c *gin.Context) {
	id, ok := validID(c)
	if !ok {
		return
	}
	var body request
	if !bindJSON(c, &body) {
		return
	}
	value, err := h.service.Update(c.Request.Context(), auditMetadata(c), id, body.input())
	if err != nil {
		writeError(c, value, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// retry godoc
// @Summary 重试知识库同步
// @Tags 知识库管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Success 200 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID}/sync/retry [post]
func (h *Handler) retry(c *gin.Context) {
	id, ok := validID(c)
	if !ok {
		return
	}
	value, err := h.service.Retry(c.Request.Context(), auditMetadata(c), id)
	if err != nil {
		writeError(c, value, err)
		return
	}
	writeSuccess(c, http.StatusOK, value)
}

// delete godoc
// @Summary 删除空产品知识库
// @Tags 知识库管理
// @Security BearerAuth
// @Param knowledgeBaseID path string true "知识库 ID"
// @Success 204
// @Failure 400 {object} apiEnvelope
// @Failure 401 {object} apiEnvelope
// @Failure 403 {object} apiEnvelope
// @Failure 404 {object} apiEnvelope
// @Failure 409 {object} apiEnvelope
// @Failure 502 {object} apiEnvelope
// @Router /api/v1/knowledge-bases/{knowledgeBaseID} [delete]
func (h *Handler) delete(c *gin.Context) {
	id, ok := validID(c)
	if !ok {
		return
	}
	service, ok := h.service.(DeletionHandlerService)
	if !ok {
		platformhttp.WriteError(c, http.StatusInternalServerError, platformhttp.CodeInternalError, "系统错误", nil)
		return
	}
	value, err := service.Delete(c.Request.Context(), auditMetadata(c), id)
	if err != nil {
		writeError(c, value, err)
		return
	}
	c.Status(http.StatusNoContent)
}

func validID(c *gin.Context) (string, bool) {
	id := strings.TrimSpace(c.Param("knowledgeBaseID"))
	if !strings.HasPrefix(id, "kb_") || len(id) <= len("kb_") || len(id) > 64 {
		writeFields(c, map[string]string{"knowledgeBaseId": "知识库 ID 不合法"})
		return "", false
	}
	return id, true
}

func bindJSON(c *gin.Context, value any) bool {
	if err := c.ShouldBindJSON(value); err != nil {
		writeFields(c, map[string]string{"body": "参数错误"})
		return false
	}
	return true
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

func auditMetadata(c *gin.Context) AuditMetadata {
	principal, _ := auth.PrincipalFromContext(c.Request.Context())
	meta, _ := platformhttp.RequestMetaFromContext(c.Request.Context())
	return AuditMetadata{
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
		platformhttp.WriteError(c, syncErr.HTTPStatus, syncErr.HTTPStatus, syncErr.Message, value)
	case errors.Is(err, ErrInvalid):
		platformhttp.WriteError(c, http.StatusBadRequest, platformhttp.CodeBadRequest, err.Error(), value)
	case errors.Is(err, ErrNotFound):
		platformhttp.WriteError(c, http.StatusNotFound, platformhttp.CodeNotFound, err.Error(), value)
	case errors.Is(err, ErrConflict):
		platformhttp.WriteError(c, http.StatusConflict, http.StatusConflict, err.Error(), value)
	default:
		platformhttp.WriteError(c, http.StatusInternalServerError, platformhttp.CodeInternalError, "系统错误", value)
	}
}
