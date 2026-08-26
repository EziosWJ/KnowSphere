package knowledgebase

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestHandlerSeparatesCreateAndOrdinaryUpdateRuntimeContracts(t *testing.T) {
	gin.SetMode(gin.TestMode)
	service := &handlerContractService{}
	handler, err := NewHandler(service)
	if err != nil {
		t.Fatalf("NewHandler() error = %v", err)
	}
	router := gin.New()
	RegisterRoutes(router.Group("/api/v1/knowledge-bases"), handler)

	createResponse := httptest.NewRecorder()
	createRequest := httptest.NewRequest(http.MethodPost, "/api/v1/knowledge-bases", strings.NewReader(`{"name":"创建库","description":"说明"}`))
	createRequest.Header.Set("Content-Type", "application/json")
	router.ServeHTTP(createResponse, createRequest)
	if createResponse.Code != http.StatusCreated {
		t.Fatalf("create status = %d, want %d", createResponse.Code, http.StatusCreated)
	}
	if service.created.Name != "创建库" || service.created.Description == nil || *service.created.Description != "说明" {
		t.Fatalf("create input = %#v, want name and description only", service.created)
	}

	updateResponse := httptest.NewRecorder()
	updateRequest := httptest.NewRequest(http.MethodPut, "/api/v1/knowledge-bases/kb_01J5P1D5HANDLER0000000000", strings.NewReader(`{"name":"仅改名称"}`))
	updateRequest.Header.Set("Content-Type", "application/json")
	router.ServeHTTP(updateResponse, updateRequest)
	if updateResponse.Code != http.StatusOK {
		t.Fatalf("update status = %d, want %d", updateResponse.Code, http.StatusOK)
	}
	if service.updated.Name == nil || *service.updated.Name != "仅改名称" {
		t.Fatalf("update name = %#v, want submitted name", service.updated.Name)
	}
	if service.updated.Description != nil || service.updated.DescriptionSet {
		t.Fatalf("omitted update description = %#v, want omitted field preserved", service.updated)
	}

	clearResponse := httptest.NewRecorder()
	clearRequest := httptest.NewRequest(http.MethodPut, "/api/v1/knowledge-bases/kb_01J5P1D5HANDLER0000000000", strings.NewReader(`{"description":null}`))
	clearRequest.Header.Set("Content-Type", "application/json")
	router.ServeHTTP(clearResponse, clearRequest)
	if clearResponse.Code != http.StatusOK {
		t.Fatalf("explicit null update status = %d, want %d", clearResponse.Code, http.StatusOK)
	}
	if service.updated.Description != nil || !service.updated.DescriptionSet {
		t.Fatalf("explicit null description = %#v, want clear operation", service.updated)
	}

	profileResponse := httptest.NewRecorder()
	profileRequest := httptest.NewRequest(http.MethodPut, "/api/v1/knowledge-bases/kb_01J5P1D5HANDLER0000000000", strings.NewReader(`{"ragProfileId":"profile_other"}`))
	profileRequest.Header.Set("Content-Type", "application/json")
	router.ServeHTTP(profileResponse, profileRequest)
	if profileResponse.Code != http.StatusBadRequest {
		t.Fatalf("profile switch status = %d, want %d", profileResponse.Code, http.StatusBadRequest)
	}

	emptyResponse := httptest.NewRecorder()
	emptyRequest := httptest.NewRequest(http.MethodPut, "/api/v1/knowledge-bases/kb_01J5P1D5HANDLER0000000000", strings.NewReader(`{}`))
	emptyRequest.Header.Set("Content-Type", "application/json")
	router.ServeHTTP(emptyResponse, emptyRequest)
	if emptyResponse.Code != http.StatusBadRequest {
		t.Fatalf("empty update status = %d, want %d", emptyResponse.Code, http.StatusBadRequest)
	}
}

type handlerContractService struct {
	created CreateInput
	updated UpdateInput
}

func (s *handlerContractService) Create(_ context.Context, _ AuditMetadata, input CreateInput) (*KnowledgeBase, error) {
	s.created = input
	return &KnowledgeBase{KnowledgeBaseID: "kb_01J5P1D5HANDLER0000000000", Name: input.Name, Description: input.Description}, nil
}

func (s *handlerContractService) List(context.Context, PageQuery) (Page, error) {
	return Page{}, nil
}

func (s *handlerContractService) Get(context.Context, string) (*KnowledgeBase, error) {
	return &KnowledgeBase{}, nil
}

func (s *handlerContractService) Update(_ context.Context, _ AuditMetadata, _ string, input UpdateInput) (*KnowledgeBase, error) {
	s.updated = input
	if input.Name == nil && !input.DescriptionSet {
		return nil, ErrInvalid
	}
	return &KnowledgeBase{KnowledgeBaseID: "kb_01J5P1D5HANDLER0000000000", Name: "仅改名称"}, nil
}

func (s *handlerContractService) Retry(context.Context, AuditMetadata, string) (*KnowledgeBase, error) {
	return &KnowledgeBase{}, nil
}
