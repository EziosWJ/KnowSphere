package knowledgebase

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestDeleteKnowledgeBaseRejectsNonEmptyProductWithoutCallingRAG(t *testing.T) {
	store := &deleteKnowledgeBaseStore{hasDocuments: true, item: KnowledgeBase{
		KnowledgeBaseID: "kb_nonempty", Status: ProductStatusActive,
	}}
	rag := &deleteKnowledgeBaseRAG{}
	service, err := NewService(store, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	_, err = service.Delete(context.Background(), AuditMetadata{ActorID: 7}, "kb_nonempty")
	if !errors.Is(err, ErrConflict) {
		t.Fatalf("Delete() error = %v, want ErrConflict", err)
	}
	if rag.deleteCalls != 0 || store.markDeletedCalls != 0 {
		t.Fatalf("deletion side effects = rag:%d product:%d, want none", rag.deleteCalls, store.markDeletedCalls)
	}
}

func TestDeleteEmptyKnowledgeBaseIsIdempotentAndAuditedOnce(t *testing.T) {
	store := &deleteKnowledgeBaseStore{item: KnowledgeBase{
		KnowledgeBaseID: "kb_empty", Status: ProductStatusActive,
	}}
	rag := &deleteKnowledgeBaseRAG{}
	service, err := NewService(store, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	first, err := service.Delete(context.Background(), AuditMetadata{ActorID: 7}, "kb_empty")
	if err != nil || first == nil || first.Status != ProductStatusDeleted {
		t.Fatalf("first Delete() = %#v, %v, want deleted value", first, err)
	}
	second, err := service.Delete(context.Background(), AuditMetadata{ActorID: 7}, "kb_empty")
	if err != nil || second == nil || second.Status != ProductStatusDeleted {
		t.Fatalf("second Delete() = %#v, %v, want idempotent deleted value", second, err)
	}
	if rag.deleteCalls != 1 || store.markDeletedCalls != 1 || len(store.audits) != 1 || store.audits[0].Action != "knowledge_base.delete" {
		t.Fatalf("idempotent effects = rag:%d product:%d audits:%#v, want one RAG/finalize/audit", rag.deleteCalls, store.markDeletedCalls, store.audits)
	}
}

type deleteKnowledgeBaseStore struct {
	item             KnowledgeBase
	hasDocuments     bool
	markDeletedCalls int
	audits           []AuditEvent
}

func (s *deleteKnowledgeBaseStore) Create(context.Context, KnowledgeBase) (KnowledgeBase, error) {
	return s.item, nil
}
func (s *deleteKnowledgeBaseStore) Find(context.Context, string) (*KnowledgeBase, error) {
	return &s.item, nil
}
func (s *deleteKnowledgeBaseStore) Page(context.Context, PageQuery) (Page, error) { return Page{}, nil }
func (s *deleteKnowledgeBaseStore) Update(context.Context, KnowledgeBase) (KnowledgeBase, error) {
	return s.item, nil
}
func (s *deleteKnowledgeBaseStore) MarkPending(context.Context, string) error { return nil }
func (s *deleteKnowledgeBaseStore) MarkSynced(context.Context, string, ragclient.Projection, AuditEvent) (*KnowledgeBase, error) {
	return &s.item, nil
}
func (s *deleteKnowledgeBaseStore) MarkFailed(context.Context, string, SyncFailure) (*KnowledgeBase, error) {
	return &s.item, nil
}
func (s *deleteKnowledgeBaseStore) HasNonDeletedDocuments(context.Context, string) (bool, error) {
	return s.hasDocuments, nil
}
func (s *deleteKnowledgeBaseStore) MarkDeleted(_ context.Context, _ string, event AuditEvent) (*KnowledgeBase, error) {
	s.markDeletedCalls++
	s.item.Status = "deleted"
	s.audits = append(s.audits, event)
	return &s.item, nil
}

type deleteKnowledgeBaseRAG struct{ deleteCalls int }

func (r *deleteKnowledgeBaseRAG) Register(context.Context, ragclient.Registration) (ragclient.Projection, bool, error) {
	return ragclient.Projection{}, false, nil
}
func (r *deleteKnowledgeBaseRAG) Update(context.Context, ragclient.UpdateRequest) (ragclient.Projection, bool, error) {
	return ragclient.Projection{}, false, nil
}
func (r *deleteKnowledgeBaseRAG) DeleteKnowledgeBase(context.Context, string) error {
	r.deleteCalls++
	return nil
}

var _ = errors.Is
var _ = time.Time{}
var _ = audit.Event{}
