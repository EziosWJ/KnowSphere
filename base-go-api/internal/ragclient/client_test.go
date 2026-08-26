package ragclient

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime/multipart"
	"net/http"
	"strings"
	"testing"
	"time"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

func TestClientRegisterPropagatesRequestIDAndKeepsInternalKeyOutOfErrors(t *testing.T) {
	const secret = "rag-test-secret"
	client, err := NewClient("https://rag.test", secret)
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodPost || request.URL.Path != "/v1/knowledge-bases" {
			t.Fatalf("request = %s %s, want POST /v1/knowledge-bases", request.Method, request.URL.Path)
		}
		if got := request.Header.Get("X-API-Key"); got != secret {
			t.Fatalf("X-API-Key = %q, want configured key", got)
		}
		if got := request.Header.Get("X-Request-ID"); got != "req_go_test" {
			t.Fatalf("X-Request-ID = %q, want propagated request id", got)
		}
		var body Registration
		if err := json.NewDecoder(request.Body).Decode(&body); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if body.KnowledgeBaseID != "kb_01J5P1D5CLIENT0000000000" {
			t.Fatalf("knowledge_base_id = %q", body.KnowledgeBaseID)
		}
		encoded, err := json.Marshal(Projection{
			KnowledgeBaseID: body.KnowledgeBaseID,
			Name:            body.Name,
			Status:          "enabled",
			DefaultRAGProfile: ProfileReference{
				ProfileID: body.DefaultRAGProfile.ProfileID,
				Version:   body.DefaultRAGProfile.Version,
			},
		})
		if err != nil {
			t.Fatalf("encode response: %v", err)
		}
		return &http.Response{
			StatusCode: http.StatusCreated,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(string(encoded))),
		}, nil
	})}
	ctx := platformhttp.ContextWithRequestID(context.Background(), "req_go_test")
	projection, created, err := client.Register(ctx, Registration{
		KnowledgeBaseID: "kb_01J5P1D5CLIENT0000000000",
		Name:            "客户端测试库",
		DefaultRAGProfile: ProfileReference{
			ProfileID: "profile_default",
			Version:   1,
		},
	})
	if err != nil {
		t.Fatalf("Register() error = %v", err)
	}
	if !created || projection.KnowledgeBaseID == "" {
		t.Fatalf("Register() = %#v, created=%v", projection, created)
	}
}

func TestClientUpdateUsesMetadataOnlyContractAndPropagatesRequestID(t *testing.T) {
	client, err := NewClient("https://rag.test", "rag-update-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodPut || request.URL.Path != "/v1/knowledge-bases/kb_update" {
			t.Fatalf("request = %s %s, want PUT knowledge-base update", request.Method, request.URL.Path)
		}
		if got := request.Header.Get("X-Request-ID"); got != "req_update" {
			t.Fatalf("X-Request-ID = %q, want propagated request id", got)
		}
		var body map[string]any
		if err := json.NewDecoder(request.Body).Decode(&body); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if body["name"] != "更新后的库" || body["description"] != "保留说明" {
			t.Fatalf("update body = %#v, want metadata fields", body)
		}
		if _, ok := body["knowledge_base_id"]; ok {
			t.Fatalf("update body leaked path identity: %#v", body)
		}
		if _, ok := body["default_rag_profile"]; ok {
			t.Fatalf("update body carried a profile switch: %#v", body)
		}
		encoded, err := json.Marshal(Projection{
			KnowledgeBaseID: "kb_update", Name: "更新后的库", Status: "enabled",
			DefaultRAGProfile: ProfileReference{ProfileID: "profile_original", Version: 1},
		})
		if err != nil {
			t.Fatalf("encode response: %v", err)
		}
		return &http.Response{
			StatusCode: http.StatusOK,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(string(encoded))),
		}, nil
	})}
	description := "保留说明"
	projection, created, err := client.Update(
		platformhttp.ContextWithRequestID(context.Background(), "req_update"),
		UpdateRequest{KnowledgeBaseID: "kb_update", Name: "更新后的库", Description: &description},
	)
	if err != nil {
		t.Fatalf("Update() error = %v", err)
	}
	if created || projection.KnowledgeBaseID != "kb_update" {
		t.Fatalf("Update() = %#v, created=%v, want idempotent update projection", projection, created)
	}
}

func TestClientUpdateSerializesExplicitDescriptionClearAsNull(t *testing.T) {
	client, err := NewClient("https://rag.test", "rag-update-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		var body map[string]any
		if err := json.NewDecoder(request.Body).Decode(&body); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if value, ok := body["description"]; !ok || value != nil {
			t.Fatalf("update body description = %#v, want explicit JSON null", body["description"])
		}
		encoded, err := json.Marshal(Projection{
			KnowledgeBaseID: "kb_update_clear", Name: "清除说明", Status: "enabled",
		})
		if err != nil {
			t.Fatalf("encode response: %v", err)
		}
		return &http.Response{
			StatusCode: http.StatusOK,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(string(encoded))),
		}, nil
	})}

	projection, _, err := client.Update(context.Background(), UpdateRequest{
		KnowledgeBaseID: "kb_update_clear",
		Name:            "清除说明",
	})
	if err != nil {
		t.Fatalf("Update() error = %v", err)
	}
	if projection.KnowledgeBaseID != "kb_update_clear" {
		t.Fatalf("projection = %#v, want explicit-clear update", projection)
	}
}

func TestClientMapsRAGErrorsToStableCodesWithoutLeakingSecret(t *testing.T) {
	const secret = "never-return-this-key"
	for _, test := range []struct {
		name       string
		statusCode int
		code       string
	}{
		{name: "profile validation", statusCode: http.StatusUnprocessableEntity, code: "RAG_PROFILE_NOT_FOUND"},
		{name: "conflict", statusCode: http.StatusConflict, code: "KNOWLEDGE_BASE_CONFLICT"},
		{name: "internal authentication", statusCode: http.StatusUnauthorized, code: "UNAUTHORIZED"},
	} {
		t.Run(test.name, func(t *testing.T) {
			client, err := NewClient("https://rag.test", secret)
			if err != nil {
				t.Fatalf("NewClient() error = %v", err)
			}
			client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
				encoded, marshalErr := json.Marshal(map[string]any{
					"request_id": "req_rag",
					"error": map[string]any{
						"code": test.code, "message": "stable failure", "stage": "api", "details": map[string]any{},
					},
				})
				if marshalErr != nil {
					t.Fatalf("encode error response: %v", marshalErr)
				}
				return &http.Response{
					StatusCode: test.statusCode,
					Header:     http.Header{"Content-Type": []string{"application/json"}},
					Body:       io.NopCloser(strings.NewReader(string(encoded))),
				}, nil
			})}
			_, _, err = client.Register(context.Background(), Registration{
				KnowledgeBaseID:   "kb_01J5P1D5CLIENT0000000000",
				Name:              "错误测试库",
				DefaultRAGProfile: ProfileReference{ProfileID: "profile_default", Version: 1},
			})
			if err == nil || !strings.Contains(err.Error(), test.code) {
				t.Fatalf("Register() error = %v, want code %q", err, test.code)
			}
			if strings.Contains(err.Error(), secret) {
				t.Fatalf("Register() error leaked internal key: %v", err)
			}
		})
	}
}

func TestClientPreservesRAGRetryableErrorSemantics(t *testing.T) {
	client, err := NewClient("https://rag.test", "test-key")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
		return &http.Response{
			StatusCode: http.StatusBadGateway,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{
				"request_id":"req_rag_retryable",
				"error":{"code":"RAG_DEPENDENCY_TIMEOUT","message":"请求超时","stage":"dependency","retryable":true,"details":{}
				}
			}`)),
		}, nil
	})}

	_, _, err = client.Register(context.Background(), Registration{
		KnowledgeBaseID: "kb_01J5P1D5CLIENT0000000000",
		Name:            "超时测试库",
		DefaultRAGProfile: ProfileReference{
			ProfileID: "profile_default",
			Version:   1,
		},
	})
	var ragErr *Error
	if !errors.As(err, &ragErr) || !ragErr.Retryable || ragErr.RequestID != "req_rag_retryable" {
		t.Fatalf("RAG error = %#v, want retryable flag and request ID", err)
	}
}

func TestClientMapsTransportFailureToDependencyUnavailable(t *testing.T) {
	client, err := NewClient("https://rag.test", "internal-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
		return nil, errors.New("connection refused")
	})}

	_, _, err = client.Register(context.Background(), Registration{
		KnowledgeBaseID:   "kb_01J5P1D5CLIENT0000000000",
		Name:              "依赖失败测试库",
		DefaultRAGProfile: ProfileReference{ProfileID: "profile_default", Version: 1},
	})
	var ragErr *Error
	if !errors.As(err, &ragErr) {
		t.Fatalf("Register() error = %v, want *Error", err)
	}
	if ragErr.Code != "RAG_DEPENDENCY_UNAVAILABLE" || ragErr.Stage != "dependency" {
		t.Fatalf("RAG error = %#v, want stable dependency error", ragErr)
	}
	if strings.Contains(err.Error(), "internal-secret") {
		t.Fatalf("Register() error leaked internal key: %v", err)
	}
}

func TestClientUploadDocumentStreamsUpstreamIdentityAndIdempotency(t *testing.T) {
	const secret = "rag-upload-secret"
	client, err := NewClient("https://rag.test", secret)
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodPost || request.URL.Path != "/v1/knowledge-bases/kb_01J5P1D5DOC000000000000/documents" {
			t.Fatalf("request = %s %s, want upstream document POST", request.Method, request.URL.Path)
		}
		if got := request.Header.Get("X-API-Key"); got != secret {
			t.Fatalf("X-API-Key = %q, want configured key", got)
		}
		if got := request.Header.Get("Idempotency-Key"); got != "upload-retry-1" {
			t.Fatalf("Idempotency-Key = %q, want stable key", got)
		}
		mediaType, params, parseErr := mimeParseMediaType(request.Header.Get("Content-Type"))
		if parseErr != nil || mediaType != "multipart/form-data" {
			t.Fatalf("Content-Type = %q, want multipart/form-data", request.Header.Get("Content-Type"))
		}
		reader := multipart.NewReader(request.Body, params["boundary"])
		fields := map[string]string{}
		for {
			part, nextErr := reader.NextPart()
			if errors.Is(nextErr, io.EOF) {
				break
			}
			if nextErr != nil {
				t.Fatalf("read multipart: %v", nextErr)
			}
			body, readErr := io.ReadAll(part)
			if readErr != nil {
				t.Fatalf("read part %q: %v", part.FormName(), readErr)
			}
			if part.FormName() == "file" {
				if part.FileName() != "guide.md" || part.Header.Get("Content-Type") != "text/markdown" {
					t.Fatalf("file headers = %#v, want filename and media type", part.Header)
				}
				fields[part.FormName()] = string(body)
			} else {
				fields[part.FormName()] = string(body)
			}
		}
		if fields["knowledge_base_id"] != "kb_01J5P1D5DOC000000000000" || fields["document_id"] != "doc_01J5P1D5DOC000000000000" {
			t.Fatalf("identity fields = %#v, want upstream kb_/doc_", fields)
		}
		if fields["file"] != "# hello world" || fields["metadata"] != `{"source":"fixture"}` {
			t.Fatalf("multipart fields = %#v, want streamed content and metadata", fields)
		}
		encoded, marshalErr := json.Marshal(DocumentProjection{
			DocumentID:      fields["document_id"],
			KnowledgeBaseID: fields["knowledge_base_id"],
			Status:          "queued",
			IndexVersion:    IndexVersion{Version: 1},
			IndexJob:        IndexJob{JobID: "job_01J5P1D5DOC000000000000"},
		})
		if marshalErr != nil {
			t.Fatalf("encode response: %v", marshalErr)
		}
		return &http.Response{
			StatusCode: http.StatusAccepted,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(string(encoded))),
		}, nil
	})}

	projection, err := client.UploadDocument(context.Background(), DocumentUpload{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000",
		DocumentID:      "doc_01J5P1D5DOC000000000000",
		Filename:        "guide.md",
		MediaType:       "text/markdown",
		Size:            int64(len("# hello world")),
		Reader:          strings.NewReader("# hello world"),
		Metadata:        `{"source":"fixture"}`,
		IdempotencyKey:  "upload-retry-1",
	})
	if err != nil {
		t.Fatalf("UploadDocument() error = %v", err)
	}
	if projection.DocumentID != "doc_01J5P1D5DOC000000000000" || projection.Status != "queued" {
		t.Fatalf("projection = %#v, want queued upstream document", projection)
	}
}

func TestClientReindexDocumentRequestsNewIndexVersion(t *testing.T) {
	client, err := NewClient("https://rag.test", "reindex-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodPost || request.URL.Path != "/v1/knowledge-bases/kb_retry/documents/doc_retry/reindex" {
			t.Fatalf("request = %s %s, want document reindex POST", request.Method, request.URL.Path)
		}
		if request.Header.Get(platformhttp.RequestIDHeader) != "req_reindex" {
			t.Fatalf("request id = %q, want req_reindex", request.Header.Get(platformhttp.RequestIDHeader))
		}
		return &http.Response{
			StatusCode: http.StatusAccepted,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{
				"document_id":"doc_retry","knowledge_base_id":"kb_retry","status":"queued",
				"index_version":{"version":2,"status":"queued","chunk_count":null},
				"index_job":{"job_id":"job_reindex","status":"queued"}
			}`)),
		}, nil
	})}

	projection, err := client.ReindexDocument(
		platformhttp.ContextWithRequestID(context.Background(), "req_reindex"), "kb_retry", "doc_retry",
	)
	if err != nil {
		t.Fatalf("ReindexDocument() error = %v", err)
	}
	if projection.DocumentID != "doc_retry" || projection.IndexVersion.Version != 2 || projection.IndexJob.JobID != "job_reindex" {
		t.Fatalf("projection = %#v, want reindex projection", projection)
	}
}

func TestClientReindexDocumentWithKeyPropagatesIdempotencyAndRequestID(t *testing.T) {
	client, err := NewClient("https://rag.test", "reindex-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Header.Get(platformhttp.RequestIDHeader) != "req_reindex_key" {
			t.Fatalf("request id = %q, want req_reindex_key", request.Header.Get(platformhttp.RequestIDHeader))
		}
		if request.Header.Get("Idempotency-Key") != "reindex-command-1" {
			t.Fatalf("idempotency key = %q, want reindex-command-1", request.Header.Get("Idempotency-Key"))
		}
		return &http.Response{
			StatusCode: http.StatusAccepted,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{
				"document_id":"doc_retry","knowledge_base_id":"kb_retry","status":"queued",
				"index_version":{"version":2,"status":"queued","chunk_count":null},
				"index_job":{"job_id":"job_reindex","status":"queued"}
			}`)),
		}, nil
	})}

	_, err = client.ReindexDocumentWithKey(
		platformhttp.ContextWithRequestID(context.Background(), "req_reindex_key"),
		"kb_retry", "doc_retry", "reindex-command-1",
	)
	if err != nil {
		t.Fatalf("ReindexDocumentWithKey() error = %v", err)
	}
}

func TestClientDeleteDocumentWithKeyPropagatesIdempotencyAndRequestID(t *testing.T) {
	client, err := NewClient("https://rag.test", "delete-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodDelete || request.URL.Path != "/v1/knowledge-bases/kb_delete/documents/doc_delete" {
			t.Fatalf("request = %s %s, want document delete", request.Method, request.URL.Path)
		}
		if request.Header.Get(platformhttp.RequestIDHeader) != "req_delete_key" {
			t.Fatalf("request id = %q, want req_delete_key", request.Header.Get(platformhttp.RequestIDHeader))
		}
		if request.Header.Get("Idempotency-Key") != "delete-command-1" {
			t.Fatalf("idempotency key = %q, want delete-command-1", request.Header.Get("Idempotency-Key"))
		}
		return &http.Response{
			StatusCode: http.StatusNoContent,
			Header:     http.Header{},
			Body:       io.NopCloser(strings.NewReader("")),
		}, nil
	})}

	err = client.DeleteDocumentWithKey(
		platformhttp.ContextWithRequestID(context.Background(), "req_delete_key"),
		"kb_delete", "doc_delete", "delete-command-1",
	)
	if err != nil {
		t.Fatalf("DeleteDocumentWithKey() error = %v", err)
	}
}

func TestClientUploadDocumentDoesNotWaitForUpstreamToConsumeBody(t *testing.T) {
	client, err := NewClient("https://rag.test", "rag-upload-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		// The upstream has accepted a response without reading the multipart
		// body. UploadDocument must close the pipe and return without waiting
		// for the writer goroutine to finish the body.
		return &http.Response{
			StatusCode: http.StatusAccepted,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body:       io.NopCloser(strings.NewReader(`{"document_id":"doc_01J5P1D5DOC000000000000","knowledge_base_id":"kb_01J5P1D5DOC000000000000"}`)),
		}, nil
	})}

	started := time.Now()
	_, err = client.UploadDocument(context.Background(), DocumentUpload{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000",
		DocumentID:      "doc_01J5P1D5DOC000000000000",
		Filename:        "guide.md",
		MediaType:       "text/markdown",
		Size:            12,
		Reader:          strings.NewReader("# hello world"),
	})
	if err != nil {
		t.Fatalf("UploadDocument() error = %v", err)
	}
	if elapsed := time.Since(started); elapsed > time.Second {
		t.Fatalf("UploadDocument() waited %s after upstream response", elapsed)
	}
}

func TestClientGetDocumentStatusPropagatesRequestIDAndDecodesExecutionProjection(t *testing.T) {
	client, err := NewClient("https://rag.test", "status-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.Method != http.MethodGet || request.URL.Path != "/v1/knowledge-bases/kb_status/documents/doc_status" {
			t.Fatalf("request = %s %s, want document status GET", request.Method, request.URL.Path)
		}
		if request.Header.Get("X-API-Key") != "status-secret" {
			t.Fatalf("X-API-Key = %q, want configured key", request.Header.Get("X-API-Key"))
		}
		if request.Header.Get("X-Request-ID") != "req_status" {
			t.Fatalf("X-Request-ID = %q, want propagated request id", request.Header.Get("X-Request-ID"))
		}
		return &http.Response{
			StatusCode: http.StatusOK,
			Header:     http.Header{"Content-Type": []string{"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{
                "document_id":"doc_status",
                "knowledge_base_id":"kb_status",
                "status":"running",
                "active_index_version":3,
                "index_version":{"version":3,"status":"running","chunk_count":null},
                "index_job":{"job_id":"job_status","document_id":"doc_status","knowledge_base_id":"kb_status","status":"running","attempts":2,"queued_at":"2026-08-18T12:00:00Z","started_at":"2026-08-18T12:00:01Z","finished_at":null,"error":null}
            }`)),
		}, nil
	})}

	ctx := platformhttp.ContextWithRequestID(context.Background(), "req_status")
	status, err := client.GetDocumentStatus(ctx, "kb_status", "doc_status")
	if err != nil {
		t.Fatalf("GetDocumentStatus() error = %v", err)
	}
	if status.DocumentID != "doc_status" || status.Status != "running" {
		t.Fatalf("status = %#v, want running doc_status", status)
	}
	if status.IndexJob.JobID != "job_status" || status.IndexJob.Attempts != 2 {
		t.Fatalf("job = %#v, want job_status/2", status.IndexJob)
	}
}

func TestClientGetDocumentStatusRejectsMismatchedNestedResource(t *testing.T) {
	client, err := NewClient("https://rag.test", "status-secret")
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	client.httpClient = &http.Client{Transport: roundTripFunc(func(*http.Request) (*http.Response, error) {
		return &http.Response{
			StatusCode: http.StatusOK,
			Body: io.NopCloser(strings.NewReader(`{
				"document_id":"doc_status","knowledge_base_id":"kb_status","status":"running",
				"index_version":{"version":2,"status":"running","chunk_count":null},
				"index_job":{"job_id":"job_status","document_id":"doc_other","knowledge_base_id":"kb_status","status":"running","attempts":1}
			}`)),
		}, nil
	})}

	_, err = client.GetDocumentStatus(context.Background(), "kb_status", "doc_status")
	var ragErr *Error
	if !errors.As(err, &ragErr) || ragErr.Code != "RAG_DEPENDENCY_ERROR" {
		t.Fatalf("GetDocumentStatus() error = %#v, want invalid dependency response", err)
	}
}

func mimeParseMediaType(value string) (string, map[string]string, error) {
	parts := strings.Split(value, ";")
	if len(parts) == 0 {
		return "", nil, errors.New("empty content type")
	}
	params := map[string]string{}
	for _, part := range parts[1:] {
		keyValue := strings.SplitN(strings.TrimSpace(part), "=", 2)
		if len(keyValue) == 2 {
			params[keyValue[0]] = strings.Trim(keyValue[1], `"`)
		}
	}
	return strings.TrimSpace(parts[0]), params, nil
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func (fn roundTripFunc) RoundTrip(request *http.Request) (*http.Response, error) {
	return fn(request)
}
