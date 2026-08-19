package app

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgedocument"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestBuildRegistersAdminKnowledgeDocumentUploadRoute(t *testing.T) {
	deps := newFakeStores().deps()
	documentService, err := knowledgedocument.NewService(
		emptyDocumentStore{}, emptyDocumentFiles{}, emptyDocumentRAG{},
	)
	if err != nil {
		t.Fatalf("create knowledge document service: %v", err)
	}
	deps.KnowledgeDocument = documentService
	router, err := Build(testConfig("test", false), readyProbe{}, deps)
	if err != nil {
		t.Fatalf("Build() error = %v", err)
	}

	for _, endpoint := range []struct {
		method string
		path   string
	}{
		{method: http.MethodPost, path: "/api/v1/knowledge-bases/kb_01J5P1D5DOC000000000000/documents"},
		{method: http.MethodGet, path: "/api/v1/knowledge-bases/kb_01J5P1D5DOC000000000000/documents"},
		{method: http.MethodGet, path: "/api/v1/knowledge-bases/kb_01J5P1D5DOC000000000000/documents/doc_01J5P1D5DOC000000000000"},
		{method: http.MethodPost, path: "/api/v1/knowledge-bases/kb_01J5P1D5DOC000000000000/documents/doc_01J5P1D5DOC000000000000/sync/refresh"},
	} {
		response := httptest.NewRecorder()
		router.ServeHTTP(response, httptest.NewRequest(endpoint.method, endpoint.path, nil))
		if response.Code != http.StatusUnauthorized {
			t.Errorf("%s %s status = %d, want %d", endpoint.method, endpoint.path, response.Code, http.StatusUnauthorized)
		}
	}
}

type emptyDocumentStore struct{}

func (emptyDocumentStore) FindKnowledgeBase(context.Context, string) (*knowledgebase.KnowledgeBase, error) {
	return nil, nil
}
func (emptyDocumentStore) FindByIdempotencyKey(context.Context, string, string) (*knowledgedocument.Document, error) {
	return nil, nil
}
func (emptyDocumentStore) CreatePending(context.Context, knowledgedocument.Document) (knowledgedocument.Document, error) {
	return knowledgedocument.Document{}, nil
}
func (emptyDocumentStore) Find(context.Context, string) (*knowledgedocument.Document, error) {
	return nil, knowledgedocument.ErrNotFound
}
func (emptyDocumentStore) FindInKnowledgeBase(context.Context, string, string) (*knowledgedocument.Document, error) {
	return nil, knowledgedocument.ErrNotFound
}
func (emptyDocumentStore) Page(context.Context, string, knowledgedocument.PageQuery) (knowledgedocument.Page, error) {
	return knowledgedocument.Page{}, nil
}
func (emptyDocumentStore) MarkPending(context.Context, string, knowledgedocument.SyncFailure) (*knowledgedocument.Document, error) {
	return nil, nil
}
func (emptyDocumentStore) MarkAccepted(context.Context, string, ragclient.DocumentProjection, audit.Event) (*knowledgedocument.Document, error) {
	return nil, nil
}
func (emptyDocumentStore) MarkRefreshed(context.Context, string, ragclient.DocumentStatus, time.Time) (*knowledgedocument.Document, error) {
	return nil, nil
}
func (emptyDocumentStore) MarkRefreshFailure(context.Context, string, knowledgedocument.SyncFailure, time.Time) (*knowledgedocument.Document, error) {
	return nil, nil
}

type emptyDocumentFiles struct{}

func (emptyDocumentFiles) UploadReader(context.Context, filemgmt.AuditMetadata, string, string, int64, io.Reader, string, string) (filemgmt.File, error) {
	return filemgmt.File{}, nil
}
func (emptyDocumentFiles) Open(context.Context, int64, bool) (filemgmt.FileResource, error) {
	return filemgmt.FileResource{Reader: readSeekCloser{Reader: strings.NewReader("")}}, nil
}
func (emptyDocumentFiles) Delete(context.Context, filemgmt.AuditMetadata, int64) error { return nil }

type emptyDocumentRAG struct{}

func (emptyDocumentRAG) UploadDocument(context.Context, ragclient.DocumentUpload) (ragclient.DocumentProjection, error) {
	return ragclient.DocumentProjection{}, nil
}
func (emptyDocumentRAG) GetDocumentStatus(context.Context, string, string) (ragclient.DocumentStatus, error) {
	return ragclient.DocumentStatus{}, nil
}

type readSeekCloser struct{ *strings.Reader }

func (readSeekCloser) Close() error { return nil }
