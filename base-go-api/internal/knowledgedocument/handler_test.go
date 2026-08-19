package knowledgedocument

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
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

type handlerServiceStub struct {
	page     Page
	document *Document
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
