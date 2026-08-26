package knowledgedocument

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

func TestUploadRejectsOversizedMultipartBeforeParsingBody(t *testing.T) {
	gin.SetMode(gin.TestMode)
	handler, err := NewHandler(handlerServiceStub{})
	if err != nil {
		t.Fatalf("NewHandler() error = %v", err)
	}
	router := gin.New()
	router.POST("/api/v1/knowledge-bases/:knowledgeBaseID/documents", handler.upload)
	request := httptest.NewRequest(
		http.MethodPost,
		"/api/v1/knowledge-bases/kb_test/documents",
		http.NoBody,
	)
	request.ContentLength = maxMultipartRequestBytes + 1
	response := httptest.NewRecorder()

	router.ServeHTTP(response, request)

	if response.Code != http.StatusRequestEntityTooLarge {
		t.Fatalf("status = %d, want %d", response.Code, http.StatusRequestEntityTooLarge)
	}
}

func TestStatusRoutesExposeDocumentListDetailAndRefresh(t *testing.T) {
	gin.SetMode(gin.TestMode)
	service := handlerServiceStub{
		page:     Page{Records: []Document{{DocumentID: "doc_status", KnowledgeBaseID: "kb_status"}}, Total: 1, Page: 1, PageSize: 20},
		document: &Document{DocumentID: "doc_status", KnowledgeBaseID: "kb_status", IndexStatus: IndexStatusSucceeded},
	}
	handler, err := NewHandler(service)
	if err != nil {
		t.Fatalf("NewHandler() error = %v", err)
	}
	router := gin.New()
	group := router.Group("/api/v1/knowledge-bases/:knowledgeBaseID/documents")
	RegisterRoutes(group, handler)

	for _, test := range []struct {
		method string
		path   string
	}{
		{method: http.MethodGet, path: "/api/v1/knowledge-bases/kb_status/documents"},
		{method: http.MethodGet, path: "/api/v1/knowledge-bases/kb_status/documents/doc_status"},
		{method: http.MethodPost, path: "/api/v1/knowledge-bases/kb_status/documents/doc_status/sync/refresh"},
	} {
		response := httptest.NewRecorder()
		router.ServeHTTP(response, httptest.NewRequest(test.method, test.path, nil))
		if response.Code != http.StatusOK {
			t.Errorf("%s %s status = %d, want %d", test.method, test.path, response.Code, http.StatusOK)
		}
	}
}

func TestRetryErrorExposesStableCodeStageRetryableAndRequestID(t *testing.T) {
	gin.SetMode(gin.TestMode)
	service := structuredErrorHandlerService{}
	handler, err := NewHandler(service)
	if err != nil {
		t.Fatalf("NewHandler() error = %v", err)
	}
	router := gin.New()
	router.Use(platformhttp.RequestMetadata())
	router.POST("/api/v1/knowledge-bases/:knowledgeBaseID/documents/:documentID/sync/retry", handler.retry)

	request := httptest.NewRequest(
		http.MethodPost,
		"/api/v1/knowledge-bases/kb_status/documents/doc_status/sync/retry",
		http.NoBody,
	)
	request.Header.Set(platformhttp.RequestIDHeader, "req_document_retry")
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)

	if response.Code != http.StatusBadGateway {
		t.Fatalf("status = %d, want %d", response.Code, http.StatusBadGateway)
	}
	var payload struct {
		Data struct {
			Code      string `json:"code"`
			Stage     string `json:"stage"`
			Retryable bool   `json:"retryable"`
			RequestID string `json:"requestId"`
		} `json:"data"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &payload); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if payload.Data.Code != "RAG_DEPENDENCY_TIMEOUT" || payload.Data.Stage != "dependency" || !payload.Data.Retryable || payload.Data.RequestID != "req_document_retry" {
		t.Fatalf("error detail = %#v, want stable product error detail", payload.Data)
	}
}

type handlerServiceStub struct {
	page     Page
	document *Document
}

type structuredErrorHandlerService struct{}

func (structuredErrorHandlerService) Upload(context.Context, audit.Metadata, UploadInput) (*Document, error) {
	return nil, nil
}

func (structuredErrorHandlerService) Retry(context.Context, audit.Metadata, string, string) (*Document, error) {
	return &Document{DocumentID: "doc_status"}, &SyncOperationError{
		HTTPStatus: http.StatusBadGateway,
		Code:       "RAG_DEPENDENCY_TIMEOUT",
		Message:    "RAG 服务请求超时",
		Stage:      "dependency",
		Retryable:  true,
	}
}

func (structuredErrorHandlerService) List(context.Context, string, PageQuery) (Page, error) {
	return Page{}, nil
}

func (structuredErrorHandlerService) Get(context.Context, string, string) (*Document, error) {
	return nil, nil
}

func (structuredErrorHandlerService) Refresh(context.Context, audit.Metadata, string, string) (*Document, error) {
	return nil, nil
}

func (handlerServiceStub) Upload(context.Context, audit.Metadata, UploadInput) (*Document, error) {
	return nil, nil
}

func (handlerServiceStub) Retry(context.Context, audit.Metadata, string, string) (*Document, error) {
	return nil, nil
}

func (s handlerServiceStub) List(context.Context, string, PageQuery) (Page, error) {
	return s.page, nil
}

func (s handlerServiceStub) Get(context.Context, string, string) (*Document, error) {
	return s.document, nil
}

func (handlerServiceStub) Refresh(context.Context, audit.Metadata, string, string) (*Document, error) {
	return nil, nil
}
