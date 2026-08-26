package capability

import (
	"context"
	"errors"
	"net/http"

	"github.com/gin-gonic/gin"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

type HandlerService interface {
	Read(context.Context) (Report, error)
}

type Handler struct {
	service HandlerService
}

func NewHandler(service HandlerService) (*Handler, error) {
	if service == nil {
		return nil, errors.New("capability handler service is required")
	}
	return &Handler{service: service}, nil
}

// RegisterRoutes registers only the endpoint. The composition root must wrap
// the supplied group in BearerMiddleware and RequireAdmin, just like other
// first-release knowledge-management routes.
func RegisterRoutes(router gin.IRouter, handler *Handler) {
	router.GET("", handler.get)
}

// get godoc
// @Summary 读取 RAG 能力状态
// @Tags RAG 能力
// @Security BearerAuth
// @Success 200 {object} capabilityEnvelope
// @Failure 401 {object} capabilityEnvelope
// @Failure 403 {object} capabilityEnvelope
// @Failure 502 {object} capabilityEnvelope
// @Router /api/v1/rag/capabilities [get]
func (h *Handler) get(c *gin.Context) {
	report, err := h.service.Read(c.Request.Context())
	if err != nil {
		handleError(c, err)
		return
	}
	platformhttp.OK(c, report)
}

type capabilityEnvelope struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    Report `json:"data"`
}

func handleError(c *gin.Context, err error) {
	var ragErr *ragclient.Error
	if errors.As(err, &ragErr) {
		data := gin.H{"code": ragErr.Code, "stage": ragErr.Stage}
		platformhttp.WriteError(c, http.StatusBadGateway, http.StatusBadGateway, "RAG 能力状态暂不可用", data)
		return
	}
	platformhttp.WriteError(c, http.StatusInternalServerError, platformhttp.CodeInternalError, "系统错误", nil)
}
