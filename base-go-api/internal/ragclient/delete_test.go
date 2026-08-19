package ragclient

import (
	"context"
	"io"
	"net/http"
	"strings"
	"testing"
)

func TestDeleteResourcesAcceptNoContentAndRepeatableNotFound(t *testing.T) {
	requests := 0
	documentCalls := 0
	knowledgeBaseCalls := 0
	client, err := NewClient("https://rag.test", "test-key")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		requests++
		if request.Method != http.MethodDelete {
			t.Fatalf("method = %s, want DELETE", request.Method)
		}
		if request.URL.Path == "/v1/knowledge-bases/kb_delete/documents/doc_delete" {
			documentCalls++
			if documentCalls > 1 {
				return &http.Response{
					StatusCode: http.StatusNotFound,
					Header:     http.Header{"Content-Type": []string{"application/json"}},
					Body:       io.NopCloser(strings.NewReader(`{"error":{"code":"DOCUMENT_NOT_FOUND","message":"不存在","stage":"resource"}}`)),
				}, nil
			}
			return &http.Response{StatusCode: http.StatusNoContent, Header: http.Header{}, Body: io.NopCloser(strings.NewReader(""))}, nil
		}
		if request.URL.Path == "/v1/knowledge-bases/kb_delete" {
			knowledgeBaseCalls++
			if knowledgeBaseCalls > 1 {
				return &http.Response{
					StatusCode: http.StatusNotFound,
					Header:     http.Header{"Content-Type": []string{"application/json"}},
					Body:       io.NopCloser(strings.NewReader(`{"error":{"code":"KNOWLEDGE_BASE_NOT_FOUND","message":"不存在","stage":"resource"}}`)),
				}, nil
			}
			return &http.Response{StatusCode: http.StatusNoContent, Header: http.Header{}, Body: io.NopCloser(strings.NewReader(""))}, nil
		}
		return &http.Response{
			StatusCode: http.StatusInternalServerError,
			Header:     http.Header{},
			Body:       io.NopCloser(strings.NewReader("unexpected path")),
		}, nil
	})}

	if err := client.DeleteDocument(context.Background(), "kb_delete", "doc_delete"); err != nil {
		t.Fatalf("DeleteDocument() error = %v", err)
	}
	if err := client.DeleteDocument(context.Background(), "kb_delete", "doc_delete"); err != nil {
		t.Fatalf("repeat DeleteDocument() error = %v", err)
	}
	if err := client.DeleteKnowledgeBase(context.Background(), "kb_delete"); err != nil {
		t.Fatalf("DeleteKnowledgeBase() error = %v", err)
	}
	if err := client.DeleteKnowledgeBase(context.Background(), "kb_delete"); err != nil {
		t.Fatalf("repeat DeleteKnowledgeBase() error = %v", err)
	}
	if requests != 4 || documentCalls != 2 || knowledgeBaseCalls != 2 {
		t.Fatalf("DELETE requests = total:%d document:%d knowledge-base:%d, want 4/2/2", requests, documentCalls, knowledgeBaseCalls)
	}
}
