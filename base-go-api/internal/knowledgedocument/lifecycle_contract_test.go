package knowledgedocument

import (
	"context"
	"errors"
	"testing"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

func TestRetryRejectsUnknownExecutionStateWithoutCallingRAG(t *testing.T) {
	const documentID = "doc_unknown_execution"
	store := &fakeStore{documents: map[string]Document{
		documentID: {
			DocumentID: documentID, KnowledgeBaseID: "kb_lifecycle",
			Status: ProductStatusActive, IndexStatus: "paused",
		},
	}}
	rag := &fakeRAGClient{}
	service, err := NewService(store, &fakeFileGateway{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	ctx := platformhttp.ContextWithRequestID(context.Background(), "req-unknown-state")
	value, err := service.Retry(ctx, audit.Metadata{}, "kb_lifecycle", documentID)
	if value == nil || value.IndexStatus != "paused" {
		t.Fatalf("value = %#v, want unchanged unknown state", value)
	}
	var operationErr *SyncOperationError
	if !errors.As(err, &operationErr) {
		t.Fatalf("Retry() error = %v, want structured state error", err)
	}
	if operationErr.Code != "KNOWLEDGE_DOCUMENT_INDEX_STATE_UNKNOWN" || operationErr.Stage != "execution_state" || operationErr.RequestID != "req-unknown-state" {
		t.Fatalf("state error = %#v, want stable code/stage/request ID", operationErr)
	}
	if len(rag.requests) != 0 || len(rag.reindexes) != 0 {
		t.Fatalf("RAG calls = uploads:%d reindexes:%d, want none", len(rag.requests), len(rag.reindexes))
	}
}

func TestRetryAllowsOnlyPendingResubmitAndFailedReindex(t *testing.T) {
	for _, status := range []string{IndexStatusQueued, IndexStatusRunning, IndexStatusSucceeded} {
		t.Run(status, func(t *testing.T) {
			const documentID = "doc_command_not_allowed"
			store := &fakeStore{documents: map[string]Document{
				documentID: {
					DocumentID: documentID, KnowledgeBaseID: "kb_lifecycle",
					Status: ProductStatusActive, IndexStatus: status,
				},
			}}
			rag := &fakeRAGClient{}
			service, err := NewService(store, &fakeFileGateway{}, rag)
			if err != nil {
				t.Fatalf("NewService() error = %v", err)
			}

			_, err = service.Retry(context.Background(), audit.Metadata{}, "kb_lifecycle", documentID)
			var operationErr *SyncOperationError
			if !errors.As(err, &operationErr) || operationErr.Code != "KNOWLEDGE_DOCUMENT_COMMAND_NOT_ALLOWED" {
				t.Fatalf("Retry() error = %#v, want command-not-allowed", err)
			}
			if len(rag.requests) != 0 || len(rag.reindexes) != 0 {
				t.Fatalf("RAG calls = uploads:%d reindexes:%d, want none", len(rag.requests), len(rag.reindexes))
			}
		})
	}
}

func TestDeleteRejectsUnknownProductLifecycleWithoutTransition(t *testing.T) {
	store := &deleteStore{document: Document{
		DocumentID: "doc_unknown_lifecycle", KnowledgeBaseID: "kb_lifecycle",
		Status: "archived", IndexStatus: IndexStatusSucceeded,
	}}
	service, err := NewService(store, &deleteFiles{}, &deleteRAG{})
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	value, err := service.Delete(context.Background(), audit.Metadata{}, "kb_lifecycle", "doc_unknown_lifecycle")
	var operationErr *SyncOperationError
	if value == nil || !errors.As(err, &operationErr) {
		t.Fatalf("Delete() = %#v, %v, want structured unknown-state error", value, err)
	}
	if operationErr.Code != "KNOWLEDGE_DOCUMENT_STATE_UNKNOWN" || store.markDeletingCalls != 0 {
		t.Fatalf("state error = %#v deleting calls = %d, want no transition", operationErr, store.markDeletingCalls)
	}
}
