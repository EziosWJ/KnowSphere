package capability

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestHandlerReturnsCapabilityEnvelopeWithoutSecretsOrAddresses(t *testing.T) {
	service, err := NewService(capabilityClientFunc(func(context.Context) (ragclient.CapabilityReport, error) {
		return ragclient.CapabilityReport{Capabilities: ragclient.CapabilitySet{
			KnowledgeManagement: ragclient.CapabilityStatus{Status: "available", Reason: "FOUNDATION_READY"},
			Indexing:            ragclient.CapabilityStatus{Status: "available", Reason: "READY"},
			QuestionAnswering:   ragclient.CapabilityStatus{Status: "degraded", Reason: "RERANKER_DEGRADED"},
			Worker:              ragclient.CapabilityStatus{Status: "available", Reason: "HEARTBEAT_FRESH"},
			Reranker:            ragclient.CapabilityStatus{Status: "degraded", Reason: "MODEL_HEALTHCHECK_FAILED"},
		}}, nil
	}))
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	handler, err := NewHandler(service)
	if err != nil {
		t.Fatalf("NewHandler() error = %v", err)
	}

	gin.SetMode(gin.TestMode)
	router := gin.New()
	group := router.Group("/api/v1/rag/capabilities")
	RegisterRoutes(group, handler)

	recorder := httptest.NewRecorder()
	request := httptest.NewRequest(http.MethodGet, "/api/v1/rag/capabilities", nil)
	router.ServeHTTP(recorder, request)

	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	body := recorder.Body.String()
	if body == "" || !containsAll(body, "knowledge_management", "question_answering", "reranker") {
		t.Fatalf("body = %s, want all capability names", body)
	}
	if containsAny(body, "internal-only", "rag.internal", "api_key", "base_url") {
		t.Fatalf("body leaked internal details: %s", body)
	}
}

func TestHandlerMapsCapabilityDependencyFailureWithoutLeakingUpstreamDetails(t *testing.T) {
	service, err := NewService(capabilityClientFunc(func(context.Context) (ragclient.CapabilityReport, error) {
		return ragclient.CapabilityReport{}, &ragclient.Error{
			StatusCode: http.StatusServiceUnavailable,
			Code:       "INTERNAL_API_KEY_NOT_CONFIGURED",
			Message:    "RAG 内部 API Key 未配置",
			Stage:      "authentication",
		}
	}))
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	handler, err := NewHandler(service)
	if err != nil {
		t.Fatalf("NewHandler() error = %v", err)
	}

	gin.SetMode(gin.TestMode)
	router := gin.New()
	RegisterRoutes(router.Group("/capabilities"), handler)
	recorder := httptest.NewRecorder()
	router.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, "/capabilities", nil))

	if recorder.Code != http.StatusBadGateway {
		t.Fatalf("status = %d, want 502", recorder.Code)
	}
	var response map[string]any
	if err := json.Unmarshal(recorder.Body.Bytes(), &response); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if response["message"] != "RAG 能力状态暂不可用" {
		t.Fatalf("message = %v, want stable platform message", response["message"])
	}
	if !contains(recorder.Body.String(), "INTERNAL_API_KEY_NOT_CONFIGURED") {
		t.Fatalf("body = %s, want stable dependency code", recorder.Body.String())
	}
	if containsAny(recorder.Body.String(), "secret", "https://rag") {
		t.Fatalf("body leaked upstream details: %s", recorder.Body.String())
	}
}

func containsAll(value string, fragments ...string) bool {
	for _, fragment := range fragments {
		if !contains(value, fragment) {
			return false
		}
	}
	return true
}

func containsAny(value string, fragments ...string) bool {
	for _, fragment := range fragments {
		if contains(value, fragment) {
			return true
		}
	}
	return false
}

func contains(value, fragment string) bool {
	for index := 0; index+len(fragment) <= len(value); index++ {
		if value[index:index+len(fragment)] == fragment {
			return true
		}
	}
	return false
}
