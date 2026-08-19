package ragclient

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

func TestClientCapabilitiesReadsIndependentStatusesWithInternalAuth(t *testing.T) {
	const secret = "rag-capability-secret"
	client, err := NewClient("https://rag.test", secret)
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodGet || request.URL.Path != "/v1/capabilities" {
			t.Fatalf("request = %s %s, want GET /v1/capabilities", request.Method, request.URL.Path)
		}
		if got := request.Header.Get("X-API-Key"); got != secret {
			t.Fatalf("X-API-Key = %q, want configured key", got)
		}
		if got := request.Header.Get("X-Request-ID"); got != "req_capability" {
			t.Fatalf("X-Request-ID = %q, want propagated request id", got)
		}
		body := `{"capabilities":{"knowledge_management":{"status":"available","reason":"FOUNDATION_READY"},"indexing":{"status":"degraded","reason":"WORKER_HEARTBEAT_EXPIRED"},"question_answering":{"status":"available","reason":"READY"},"worker":{"status":"unavailable","reason":"HEARTBEAT_EXPIRED"},"reranker":{"status":"unavailable","reason":"RERANKER_NOT_CONFIGURED"}}}`
		return &http.Response{
			StatusCode: http.StatusOK,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(body)),
		}, nil
	})}

	ctx := platformhttp.ContextWithRequestID(context.Background(), "req_capability")
	report, err := client.Capabilities(ctx)
	if err != nil {
		t.Fatalf("Capabilities() error = %v", err)
	}
	if report.Capabilities["knowledge_management"].Status != "available" {
		t.Fatalf("management status = %#v, want available", report.Capabilities["knowledge_management"])
	}
	if report.Capabilities["worker"].Reason != "HEARTBEAT_EXPIRED" {
		t.Fatalf("worker capability = %#v, want safe heartbeat reason", report.Capabilities["worker"])
	}
}

func TestClientCapabilitiesDoesNotExposeInternalDetailsFromError(t *testing.T) {
	const secret = "do-not-leak-capability-key"
	client, err := NewClient("https://rag.test", secret)
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
		body, marshalErr := json.Marshal(map[string]any{
			"error": map[string]string{
				"code":    "INTERNAL_API_KEY_NOT_CONFIGURED",
				"message": "RAG readiness is unavailable",
				"stage":   "authentication",
			},
		})
		if marshalErr != nil {
			t.Fatalf("encode error response: %v", marshalErr)
		}
		return &http.Response{
			StatusCode: http.StatusServiceUnavailable,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(string(body))),
		}, nil
	})}

	_, err = client.Capabilities(context.Background())
	if err == nil || !strings.Contains(err.Error(), "INTERNAL_API_KEY_NOT_CONFIGURED") {
		t.Fatalf("Capabilities() error = %v, want stable error code", err)
	}
	if strings.Contains(err.Error(), secret) || strings.Contains(err.Error(), "https://rag.test") {
		t.Fatalf("Capabilities() error leaked internal details: %v", err)
	}
}
