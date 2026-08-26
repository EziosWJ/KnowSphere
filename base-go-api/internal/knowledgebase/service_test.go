package knowledgebase

import (
	"context"
	"errors"
	"strings"
	"testing"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestCreateRetainsFailedProductAndRetryReusesStableID(t *testing.T) {
	store := newMemoryStore()
	rag := &memoryRAGClient{
		errors: []error{&ragclient.Error{Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用"}},
	}
	service, err := NewService(store, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	created, createErr := service.Create(context.Background(), AuditMetadata{ActorID: 1}, CreateInput{Name: "产品知识库"})
	if createErr == nil {
		t.Fatal("Create() error = nil, want RAG dependency failure")
	}
	if created == nil || !strings.HasPrefix(created.KnowledgeBaseID, "kb_") {
		t.Fatalf("Create() result = %#v, want retained kb_ record", created)
	}
	if got := store.items[created.KnowledgeBaseID].SyncStatus; got != SyncStatusFailed {
		t.Fatalf("failed sync status = %q, want %q", got, SyncStatusFailed)
	}

	rag.errors = nil
	retried, retryErr := service.Retry(context.Background(), AuditMetadata{ActorID: 1}, created.KnowledgeBaseID)
	if retryErr != nil {
		t.Fatalf("Retry() error = %v", retryErr)
	}
	if retried.KnowledgeBaseID != created.KnowledgeBaseID {
		t.Fatalf("Retry() ID = %q, want stable ID %q", retried.KnowledgeBaseID, created.KnowledgeBaseID)
	}
	if retried.SyncStatus != SyncStatusSucceeded {
		t.Fatalf("retry sync status = %q, want %q", retried.SyncStatus, SyncStatusSucceeded)
	}
	if len(store.audits) != 1 || store.audits[0].Action != "knowledge_base.sync.retry" {
		t.Fatalf("audits = %#v, want one successful retry audit", store.audits)
	}
	if len(rag.registrations) != 1 || len(rag.updates) != 1 || rag.registrations[0].KnowledgeBaseID != rag.updates[0].KnowledgeBaseID {
		t.Fatalf("registrations = %#v, updates = %#v, want PUT upsert with same stable ID on retry", rag.registrations, rag.updates)
	}
}

func TestRetryAfterUpdateFailureUsesUpsertInsteadOfConflictingRegistration(t *testing.T) {
	store := newMemoryStore()
	rag := &memoryRAGClient{}
	service, err := NewService(store, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	created, err := service.Create(context.Background(), AuditMetadata{}, CreateInput{Name: "更新重试库"})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	rag.errors = []error{&ragclient.Error{Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用"}}
	updatedName := "更新后的名称"
	updated, err := service.Update(context.Background(), AuditMetadata{}, created.KnowledgeBaseID, UpdateInput{Name: &updatedName})
	if err == nil || updated == nil || updated.SyncStatus != SyncStatusFailed {
		t.Fatalf("Update() = %#v, %v, want retained failed projection", updated, err)
	}

	retried, err := service.Retry(context.Background(), AuditMetadata{}, created.KnowledgeBaseID)
	if err != nil {
		t.Fatalf("Retry() error = %v", err)
	}
	if retried.Name != "更新后的名称" || retried.SyncStatus != SyncStatusSucceeded {
		t.Fatalf("Retry() = %#v, want latest product data synchronized", retried)
	}
	if len(rag.registrations) != 1 || len(rag.updates) != 2 {
		t.Fatalf("registrations = %d, updates = %d, retry must not re-register existing projection", len(rag.registrations), len(rag.updates))
	}
}

func TestOrdinaryUpdatePreservesProfileAndOmittedMetadata(t *testing.T) {
	store := newMemoryStore()
	rag := &memoryRAGClient{}
	service, err := NewService(store, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	description := "保留说明"
	created, err := service.Create(context.Background(), AuditMetadata{}, CreateInput{
		Name:        "保留 Profile 的知识库",
		Description: &description,
	})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	profileID, profileVersion := created.RAGProfileID, created.RAGProfileVersion

	name := "仅更新名称"
	updated, err := service.Update(context.Background(), AuditMetadata{}, created.KnowledgeBaseID, UpdateInput{Name: &name})
	if err != nil {
		t.Fatalf("Update() error = %v", err)
	}
	if updated.Name != name || updated.Description == nil || *updated.Description != description {
		t.Fatalf("updated metadata = %#v, want name and omitted description preserved", updated)
	}
	if updated.RAGProfileID != profileID || updated.RAGProfileVersion != profileVersion {
		t.Fatalf("updated profile = %s/%d, want %s/%d", updated.RAGProfileID, updated.RAGProfileVersion, profileID, profileVersion)
	}
	if len(rag.updates) != 1 || rag.updates[0].DefaultRAGProfile.ProfileID != "" || rag.updates[0].DefaultRAGProfile.Version != 0 {
		t.Fatalf("RAG ordinary update = %#v, must not carry profile switch fields", rag.updates)
	}
}

func TestOrdinaryUpdateCanExplicitlyClearDescription(t *testing.T) {
	store := newMemoryStore()
	service, err := NewService(store, &memoryRAGClient{})
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	description := "待清除"
	created, err := service.Create(context.Background(), AuditMetadata{}, CreateInput{Name: "清除说明的库", Description: &description})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	empty := ""
	updated, err := service.Update(context.Background(), AuditMetadata{}, created.KnowledgeBaseID, UpdateInput{Description: &empty})
	if err != nil {
		t.Fatalf("Update() error = %v", err)
	}
	if updated.Description != nil {
		t.Fatalf("updated description = %q, want explicit clear", *updated.Description)
	}
}

func TestOrdinaryUpdateRejectsEmptyInput(t *testing.T) {
	store := newMemoryStore()
	rag := &memoryRAGClient{}
	service, err := NewService(store, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	created, err := service.Create(context.Background(), AuditMetadata{}, CreateInput{Name: "不应空更新的库"})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	updated, err := service.Update(context.Background(), AuditMetadata{}, created.KnowledgeBaseID, UpdateInput{})
	if !errors.Is(err, ErrInvalid) || updated != nil {
		t.Fatalf("Update() = %#v, %v, want ErrInvalid with no value", updated, err)
	}
	if len(rag.updates) != 0 {
		t.Fatalf("RAG updates = %d, want no upstream call", len(rag.updates))
	}
}

type memoryStore struct {
	items  map[string]KnowledgeBase
	audits []AuditEvent
}

func newMemoryStore() *memoryStore { return &memoryStore{items: map[string]KnowledgeBase{}} }

func (s *memoryStore) Create(_ context.Context, value KnowledgeBase) (KnowledgeBase, error) {
	if value.Name == "" {
		return KnowledgeBase{}, errors.New("name required")
	}
	s.items[value.KnowledgeBaseID] = value
	return value, nil
}

func (s *memoryStore) Find(_ context.Context, id string) (*KnowledgeBase, error) {
	value, ok := s.items[id]
	if !ok {
		return nil, ErrNotFound
	}
	return &value, nil
}

func (s *memoryStore) Page(context.Context, PageQuery) (Page, error) { return Page{}, nil }
func (s *memoryStore) Update(_ context.Context, value KnowledgeBase) (KnowledgeBase, error) {
	s.items[value.KnowledgeBaseID] = value
	return value, nil
}
func (s *memoryStore) MarkPending(_ context.Context, id string) error {
	value := s.items[id]
	value.SyncStatus = SyncStatusPending
	value.SyncErrorCode, value.SyncErrorMessage, value.SyncErrorStage = "", "", ""
	s.items[id] = value
	return nil
}
func (s *memoryStore) MarkSynced(_ context.Context, id string, projection ragclient.Projection, event AuditEvent) (*KnowledgeBase, error) {
	s.audits = append(s.audits, event)
	value := s.items[id]
	value.SyncStatus = SyncStatusSucceeded
	value.RAGActiveIndexVersion = projection.ActiveIndexVersion
	s.items[id] = value
	return &value, nil
}
func (s *memoryStore) MarkFailed(_ context.Context, id string, failure SyncFailure) (*KnowledgeBase, error) {
	value := s.items[id]
	value.SyncStatus = SyncStatusFailed
	value.SyncErrorCode, value.SyncErrorMessage, value.SyncErrorStage = failure.Code, failure.Message, failure.Stage
	s.items[id] = value
	return &value, nil
}

type memoryRAGClient struct {
	errors        []error
	registrations []ragclient.Registration
	updates       []ragclient.Registration
}

func (c *memoryRAGClient) Register(_ context.Context, registration ragclient.Registration) (ragclient.Projection, bool, error) {
	c.registrations = append(c.registrations, registration)
	if len(c.errors) > 0 {
		err := c.errors[0]
		c.errors = c.errors[1:]
		return ragclient.Projection{}, false, err
	}
	return ragclient.Projection{KnowledgeBaseID: registration.KnowledgeBaseID, Name: registration.Name, ActiveIndexVersion: 1}, true, nil
}
func (c *memoryRAGClient) Update(_ context.Context, request ragclient.UpdateRequest) (ragclient.Projection, bool, error) {
	c.updates = append(c.updates, ragclient.Registration{
		KnowledgeBaseID: request.KnowledgeBaseID,
		Name:            request.Name,
		Description:     request.Description,
	})
	if len(c.errors) > 0 {
		err := c.errors[0]
		c.errors = c.errors[1:]
		return ragclient.Projection{}, false, err
	}
	return ragclient.Projection{KnowledgeBaseID: request.KnowledgeBaseID, Name: request.Name, ActiveIndexVersion: 1}, false, nil
}
