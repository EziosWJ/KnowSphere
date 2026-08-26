package ragclient

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

func TestClientChatPropagatesRequestIDAndDecodesTrialEnvelope(t *testing.T) {
	const secret = "chat-secret"
	client, err := NewClient("https://rag.test", secret)
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	requests := 0
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		requests++
		if request.Method != http.MethodPost || request.URL.Path != "/v1/chat" {
			t.Fatalf("request = %s %s, want POST /v1/chat", request.Method, request.URL.Path)
		}
		if request.Header.Get("X-API-Key") != secret {
			t.Fatalf("X-API-Key = %q, want configured key", request.Header.Get("X-API-Key"))
		}
		if request.Header.Get("X-Request-ID") != "req_trial" {
			t.Fatalf("X-Request-ID = %q, want req_trial", request.Header.Get("X-Request-ID"))
		}
		var body ChatRequest
		if err := json.NewDecoder(request.Body).Decode(&body); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if body.Query != "如何办理？" || len(body.KnowledgeBaseIDs) != 2 || body.KnowledgeBaseIDs[1] != "kb_b" {
			t.Fatalf("request body = %#v, want query and both knowledge bases", body)
		}
		return &http.Response{
			StatusCode: http.StatusOK,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{
                "request_id":"req_trial",
                "status":"answered",
                "answer":"请准备材料。[c1]",
                "citations":[{"citation_id":"c1","document_id":"doc_a","chunk_id":"chunk_a","page":2,"title":"指南"}],
                "reranker_degraded":true,
                "usage":{"total_tokens":12},
                "timings_ms":{"total":18.5},
                "finish_reason":"stop",
                "invalid_citation_ids":[]
            }`)),
		}, nil
	})}

	ctx := platformhttp.ContextWithRequestID(context.Background(), "req_trial")
	result, err := client.Chat(ctx, ChatRequest{
		Query:            "如何办理？",
		KnowledgeBaseIDs: []string{"kb_a", "kb_b"},
		MetadataFilter:   map[string]any{"channel": "window"},
		Debug:            true,
	})
	if err != nil {
		t.Fatalf("Chat() error = %v", err)
	}
	if requests != 1 {
		t.Fatalf("upstream requests = %d, want exactly one non-retried request", requests)
	}
	if result.RequestID != "req_trial" || !result.RerankerDegraded || result.Citations[0].DocumentID != "doc_a" {
		t.Fatalf("result = %#v, want request ID, degradation and citation", result)
	}
}

func TestClientChatPropagatesRemainingDeadlineWithoutRetry(t *testing.T) {
	client, err := NewClient("https://rag.test", "chat-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Header.Get(RequestDeadlineHeader) == "" {
			t.Fatal("request deadline header is empty")
		}
		if request.Header.Get(RequestTimeoutHeader) == "" {
			t.Fatal("request timeout header is empty")
		}
		return &http.Response{
			StatusCode: http.StatusOK,
			Body:       io.NopCloser(strings.NewReader(`{"request_id":"req_deadline","status":"answered","answer":"答案","citations":[],"reranker_degraded":false,"usage":{},"timings_ms":{"total":1},"finish_reason":"stop","invalid_citation_ids":[]}`)),
		}, nil
	})}
	ctx, cancel := context.WithTimeout(platformhttp.ContextWithRequestID(context.Background(), "req_deadline"), time.Second)
	defer cancel()
	if _, err := client.Chat(ctx, ChatRequest{Query: "问题", KnowledgeBaseIDs: []string{"kb_a"}}); err != nil {
		t.Fatalf("Chat() error = %v", err)
	}
}

func TestClientChatPreservesStableRAGErrorAndRequestIDWithoutRetry(t *testing.T) {
	client, err := NewClient("https://rag.test", "chat-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	requests := 0
	client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
		requests++
		return &http.Response{
			StatusCode: http.StatusUnprocessableEntity,
			Body: io.NopCloser(strings.NewReader(`{
                "request_id":"req_rejected",
                "error":{"code":"INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES","message":"索引不兼容","stage":"retrieval","details":{"knowledge_base_ids":["kb_b"]}}
            }`)),
		}, nil
	})}

	_, err = client.Chat(platformhttp.ContextWithRequestID(context.Background(), "req_rejected"), ChatRequest{
		Query:            "问题",
		KnowledgeBaseIDs: []string{"kb_a", "kb_b"},
	})
	if err == nil {
		t.Fatal("Chat() error = nil, want stable RAG error")
	}
	var ragErr *Error
	if !errors.As(err, &ragErr) {
		t.Fatalf("Chat() error = %T %v, want *Error", err, err)
	}
	if ragErr.Code != "INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES" || ragErr.Stage != "retrieval" || ragErr.RequestID != "req_rejected" {
		t.Fatalf("RAG error = %#v, want stable code/stage/request ID", ragErr)
	}
	ids, ok := ragErr.Details["knowledge_base_ids"].([]any)
	if !ok || len(ids) != 1 || ids[0] != "kb_b" {
		t.Fatalf("RAG error details = %#v, want knowledge base IDs", ragErr.Details)
	}
	if requests != 1 {
		t.Fatalf("upstream requests = %d, want exactly one non-retried request", requests)
	}
}

func TestClientChatMapsTimeoutToStableDependencyTimeoutWithoutRetry(t *testing.T) {
	client, err := NewClient("https://rag.test", "chat-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	requests := 0
	client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
		requests++
		return nil, context.DeadlineExceeded
	})}

	_, err = client.Chat(platformhttp.ContextWithRequestID(context.Background(), "req_timeout"), ChatRequest{
		Query:            "问题",
		KnowledgeBaseIDs: []string{"kb_a"},
	})
	var ragErr *Error
	if !errors.As(err, &ragErr) {
		t.Fatalf("Chat() error = %T %v, want *Error", err, err)
	}
	if ragErr.Code != "RAG_DEPENDENCY_TIMEOUT" || ragErr.Stage != "dependency" || ragErr.RequestID != "req_timeout" {
		t.Fatalf("RAG error = %#v, want stable timeout and request ID", ragErr)
	}
	if requests != 1 {
		t.Fatalf("upstream requests = %d, want exactly one non-retried request", requests)
	}
}
