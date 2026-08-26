package knowledgebase

import (
	"context"
	"errors"
	"net/http"

	"github.com/gin-gonic/gin"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

type TrialHandlerService interface {
	Ask(context.Context, TrialInput) (TrialResult, error)
}

type TrialHandler struct {
	service TrialHandlerService
}

func NewTrialHandler(service TrialHandlerService) (*TrialHandler, error) {
	if service == nil {
		return nil, errors.New("knowledge base trial handler service is required")
	}
	return &TrialHandler{service: service}, nil
}

// RegisterTrialRoutes adds the administrator-only stateless trial endpoint to
// the supplied knowledge-base group. The composition root supplies bearer and
// ADMIN middleware around that group.
func RegisterTrialRoutes(router gin.IRouter, handler *TrialHandler) {
	router.POST("/chat", handler.ask)
}

type trialRequest struct {
	Query            string         `json:"query"`
	KnowledgeBaseIDs []string       `json:"knowledgeBaseIds"`
	MetadataFilter   map[string]any `json:"metadataFilter"`
}

// ask godoc
// @Summary 知识库非流式试问
// @Tags 知识库试问
// @Security BearerAuth
// @Param request body trialRequest true "知识库试问"
// @Success 200 {object} trialResponseEnvelope
// @Failure 400 {object} trialErrorEnvelope
// @Failure 401 {object} trialErrorEnvelope
// @Failure 403 {object} trialErrorEnvelope
// @Failure 422 {object} trialErrorEnvelope
// @Failure 502 {object} trialErrorEnvelope
// @Failure 504 {object} trialErrorEnvelope
// @Router /api/v1/knowledge-bases/chat [post]
func (h *TrialHandler) ask(c *gin.Context) {
	var body trialRequest
	if err := c.ShouldBindJSON(&body); err != nil {
		writeTrialError(c, &TrialRejectedError{
			HTTPStatus: http.StatusBadRequest,
			Code:       "VALIDATION_ERROR",
			Message:    "参数错误",
			Stage:      "request",
		})
		return
	}
	result, err := h.service.Ask(c.Request.Context(), TrialInput{
		Query:            body.Query,
		KnowledgeBaseIDs: body.KnowledgeBaseIDs,
		MetadataFilter:   body.MetadataFilter,
		// Product trial is intentionally non-debug and non-streaming.
		Debug: false,
	})
	if err != nil {
		writeTrialError(c, err)
		return
	}
	platformhttp.OK(c, result)
}

type trialResponseEnvelope struct {
	Code    int         `json:"code"`
	Message string      `json:"message"`
	Data    TrialResult `json:"data"`
}

type trialErrorDetail struct {
	Code       string   `json:"code"`
	Stage      string   `json:"stage"`
	Retryable  bool     `json:"retryable"`
	RequestID  string   `json:"requestId,omitempty"`
	ProblemIDs []string `json:"problemIds,omitempty"`
}

type trialErrorEnvelope struct {
	Code    int              `json:"code"`
	Message string           `json:"message"`
	Data    trialErrorDetail `json:"data"`
}

func writeTrialError(c *gin.Context, err error) {
	statusCode := http.StatusInternalServerError
	message := "系统错误"
	detail := trialErrorDetail{Code: "INTERNAL_ERROR", Stage: "internal", RequestID: platformhttp.RequestIDFromContext(c.Request.Context())}
	var rejected *TrialRejectedError
	var dependency *TrialDependencyError
	var lookup *TrialLookupError
	switch {
	case errors.As(err, &rejected):
		statusCode = rejected.HTTPStatus
		if statusCode == 0 {
			statusCode = http.StatusUnprocessableEntity
		}
		message = rejected.Message
		detail = trialErrorDetail{Code: rejected.Code, Stage: rejected.Stage, Retryable: rejected.Retryable, RequestID: rejected.RequestID, ProblemIDs: rejected.ProblemIDs}
	case errors.As(err, &dependency):
		statusCode = dependency.HTTPStatus
		if statusCode == 0 {
			statusCode = http.StatusBadGateway
		}
		message = dependency.Message
		detail = trialErrorDetail{Code: dependency.Code, Stage: dependency.Stage, Retryable: dependency.Retryable, RequestID: dependency.RequestID, ProblemIDs: dependency.ProblemIDs}
	case errors.As(err, &lookup):
		statusCode = lookup.HTTPStatus
		if statusCode == 0 {
			statusCode = http.StatusInternalServerError
		}
		message = lookup.Message
		detail = trialErrorDetail{Code: lookup.Code, Stage: lookup.Stage, Retryable: lookup.Retryable, RequestID: lookup.RequestID}
	default:
		message = "系统错误"
	}
	if detail.RequestID == "" {
		detail.RequestID = platformhttp.RequestIDFromContext(c.Request.Context())
	}
	platformhttp.WriteError(c, statusCode, statusCode, message, detail)
}
