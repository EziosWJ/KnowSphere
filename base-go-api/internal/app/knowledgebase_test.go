package app

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestBuildRegistersAdminKnowledgeBaseRoutes(t *testing.T) {
	deps := newFakeStores().deps()
	service, err := knowledgebase.NewService(emptyKnowledgeBaseStore{}, emptyRAGClient{})
	if err != nil {
		t.Fatalf("create knowledge base service: %v", err)
	}
	deps.KnowledgeBase = service
	router, err := Build(testConfig("test", false), readyProbe{}, deps)
	if err != nil {
		t.Fatalf("Build() error = %v", err)
	}

	for _, endpoint := range []struct {
		method string
		path   string
	}{
		{method: http.MethodGet, path: "/api/v1/knowledge-bases"},
		{method: http.MethodGet, path: "/api/v1/knowledge-bases/kb_01J5P1D5APP000000000000"},
		{method: http.MethodPost, path: "/api/v1/knowledge-bases/kb_01J5P1D5APP000000000000/sync/retry"},
	} {
		response := httptest.NewRecorder()
		router.ServeHTTP(response, httptest.NewRequest(endpoint.method, endpoint.path, nil))
		if response.Code != http.StatusUnauthorized {
			t.Errorf("%s %s status = %d, want %d", endpoint.method, endpoint.path, response.Code, http.StatusUnauthorized)
		}
	}
}

type emptyKnowledgeBaseStore struct{}

func (emptyKnowledgeBaseStore) Create(context.Context, knowledgebase.KnowledgeBase) (knowledgebase.KnowledgeBase, error) {
	return knowledgebase.KnowledgeBase{}, nil
}
func (emptyKnowledgeBaseStore) Find(context.Context, string) (*knowledgebase.KnowledgeBase, error) {
	return nil, knowledgebase.ErrNotFound
}
func (emptyKnowledgeBaseStore) Page(context.Context, knowledgebase.PageQuery) (knowledgebase.Page, error) {
	return knowledgebase.Page{}, nil
}
func (emptyKnowledgeBaseStore) Update(context.Context, knowledgebase.KnowledgeBase) (knowledgebase.KnowledgeBase, error) {
	return knowledgebase.KnowledgeBase{}, nil
}
func (emptyKnowledgeBaseStore) MarkPending(context.Context, string) error { return nil }
func (emptyKnowledgeBaseStore) MarkSynced(context.Context, string, ragclient.Projection, audit.Event) (*knowledgebase.KnowledgeBase, error) {
	return nil, nil
}
func (emptyKnowledgeBaseStore) MarkFailed(context.Context, string, knowledgebase.SyncFailure) (*knowledgebase.KnowledgeBase, error) {
	return nil, nil
}

type emptyRAGClient struct{}

func (emptyRAGClient) Register(context.Context, ragclient.Registration) (ragclient.Projection, bool, error) {
	return ragclient.Projection{}, false, nil
}
func (emptyRAGClient) Update(context.Context, ragclient.UpdateRequest) (ragclient.Projection, bool, error) {
	return ragclient.Projection{}, false, nil
}
