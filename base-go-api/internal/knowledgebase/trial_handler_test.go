package knowledgebase

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
	"github.com/gin-gonic/gin"
)

func TestTrialHandlerReturnsUnifiedSuccessEnvelope(t *testing.T) {
	service := trialHandlerServiceFunc(func(ctx context.Context, input TrialInput) (TrialResult, error) {
		if platformhttp.RequestIDFromContext(ctx) != "req_handler" {
			t.Fatalf("request ID = %q, want req_handler", platformhttp.RequestIDFromContext(ctx))
		}
		if len(input.KnowledgeBaseIDs) != 2 {
			t.Fatalf("knowledge base IDs = %#v, want two IDs", input.KnowledgeBaseIDs)
		}
		return TrialResult{
			RequestID:    "req_handler",
			Status:       "answered",
			Answer:       "答案",
			Citations:    []TrialCitation{{CitationID: "c1", DocumentID: "doc_1", ChunkID: "chunk_1"}},
			Degraded:     true,
			Usage:        map[string]any{"total_tokens": 8},
			TimingMS:     map[string]float64{"total": 12.5},
			FinishReason: "stop",
		}, nil
	})
	handler, err := NewTrialHandler(service)
	if err != nil {
		t.Fatalf("NewTrialHandler() error = %v", err)
	}

	gin.SetMode(gin.TestMode)
	router := gin.New()
	router.Use(platformhttp.RequestMetadata())
	RegisterTrialRoutes(router.Group("/api/v1/knowledge-bases"), handler)
	recorder := httptest.NewRecorder()
	request := httptest.NewRequest(http.MethodPost, "/api/v1/knowledge-bases/chat", strings.NewReader(`{"query":"问题","knowledgeBaseIds":["kb_a","kb_b"]}`))
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("X-Request-ID", "req_handler")
	router.ServeHTTP(recorder, request)

	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	var response struct {
		Code int `json:"code"`
		Data struct {
			Answer       string             `json:"answer"`
			Degraded     bool               `json:"degraded"`
			RequestID    string             `json:"requestId"`
			Citations    []any              `json:"citations"`
			Usage        map[string]any     `json:"usage"`
			TimingMS     map[string]float64 `json:"timingMs"`
			FinishReason string             `json:"finishReason"`
		} `json:"data"`
	}
	if err := json.Unmarshal(recorder.Body.Bytes(), &response); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if response.Code != http.StatusOK || response.Data.Answer != "答案" || !response.Data.Degraded || response.Data.RequestID != "req_handler" || response.Data.FinishReason != "stop" {
		t.Fatalf("response = %#v, want unified trial data", response)
	}
	if recorder.Header().Get(platformhttp.RequestIDHeader) != "req_handler" {
		t.Fatalf("response X-Request-ID = %q, want req_handler", recorder.Header().Get(platformhttp.RequestIDHeader))
	}
}

func TestTrialHandlerPreservesRAGStableErrorStageCodeAndProblemIDs(t *testing.T) {
	service := trialHandlerServiceFunc(func(context.Context, TrialInput) (TrialResult, error) {
		return TrialResult{}, &TrialDependencyError{
			HTTPStatus: 422,
			Code:       "INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES",
			Message:    "索引不兼容",
			Stage:      "retrieval",
			RequestID:  "req_reject",
			ProblemIDs: []string{"kb_b"},
		}
	})
	handler, err := NewTrialHandler(service)
	if err != nil {
		t.Fatalf("NewTrialHandler() error = %v", err)
	}
	gin.SetMode(gin.TestMode)
	router := gin.New()
	router.Use(platformhttp.RequestMetadata())
	RegisterTrialRoutes(router, handler)
	recorder := httptest.NewRecorder()
	request := httptest.NewRequest(http.MethodPost, "/chat", strings.NewReader(`{"query":"问题","knowledgeBaseIds":["kb_a"]}`))
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("X-Request-ID", "req_reject")
	router.ServeHTTP(recorder, request)

	if recorder.Code != http.StatusUnprocessableEntity {
		t.Fatalf("status = %d, want 422; body=%s", recorder.Code, recorder.Body.String())
	}
	if !strings.Contains(recorder.Body.String(), "INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES") || !strings.Contains(recorder.Body.String(), "retrieval") || !strings.Contains(recorder.Body.String(), "kb_b") {
		t.Fatalf("body = %s, want stable error fields and problem ID", recorder.Body.String())
	}
}

func TestTrialHandlerRejectsMalformedRequest(t *testing.T) {
	handler, err := NewTrialHandler(trialHandlerServiceFunc(func(context.Context, TrialInput) (TrialResult, error) {
		return TrialResult{}, &TrialRejectedError{HTTPStatus: http.StatusBadRequest, Code: "VALIDATION_ERROR", Message: "参数错误", Stage: "request"}
	}))
	if err != nil {
		t.Fatalf("NewTrialHandler() error = %v", err)
	}
	gin.SetMode(gin.TestMode)
	router := gin.New()
	RegisterTrialRoutes(router, handler)
	recorder := httptest.NewRecorder()
	request := httptest.NewRequest(http.MethodPost, "/chat", strings.NewReader(`{"query":"","knowledgeBaseIds":[]}`))
	request.Header.Set("Content-Type", "application/json")
	router.ServeHTTP(recorder, request)
	if recorder.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400", recorder.Code)
	}
}

type trialHandlerServiceFunc func(context.Context, TrialInput) (TrialResult, error)

func (fn trialHandlerServiceFunc) Ask(ctx context.Context, input TrialInput) (TrialResult, error) {
	return fn(ctx, input)
}
