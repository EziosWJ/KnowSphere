package app

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/capability"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestBuildRegistersAdminRAGCapabilityRoute(t *testing.T) {
	deps := newFakeStores().deps()
	service, err := capability.NewService(capabilityClientStub{})
	if err != nil {
		t.Fatalf("create capability service: %v", err)
	}
	deps.Capability = service
	router, err := Build(testConfig("test", false), readyProbe{}, deps)
	if err != nil {
		t.Fatalf("Build() error = %v", err)
	}

	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/api/v1/rag/capabilities", nil))
	if response.Code != http.StatusUnauthorized {
		t.Fatalf("capability route status = %d, want %d", response.Code, http.StatusUnauthorized)
	}
}

type capabilityClientStub struct{}

func (capabilityClientStub) Capabilities(context.Context) (ragclient.CapabilityReport, error) {
	return ragclient.CapabilityReport{}, nil
}
