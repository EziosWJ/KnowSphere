package knowledgedocument

import (
	"context"
	"errors"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestDeleteMarksDeletingBeforeRAGAndSoftDeletesFileAfterConfirmation(t *testing.T) {
	store := &deleteStore{document: Document{
		DocumentID: "doc_delete", KnowledgeBaseID: "kb_delete", FileID: 41,
		Status: ProductStatusActive, IndexStatus: IndexStatusSucceeded,
	}, order: &[]string{}}
	files := &deleteFiles{order: store.order}
	rag := &deleteRAG{order: store.order}
	service, err := NewService(store, files, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	deleted, err := service.Delete(context.Background(), audit.Metadata{ActorID: 7}, "kb_delete", "doc_delete")
	if err != nil {
		t.Fatalf("Delete() error = %v", err)
	}
	if deleted == nil || deleted.Status != ProductStatusDeleted {
		t.Fatalf("deleted = %#v, want deleted product status", deleted)
	}
	if store.markDeletingCalls != 1 || store.markDeletedCalls != 1 {
		t.Fatalf("state transitions = deleting:%d deleted:%d, want one each", store.markDeletingCalls, store.markDeletedCalls)
	}
	if files.deleteCalls != 1 || rag.deleteCalls != 1 {
		t.Fatalf("cleanup calls = file:%d rag:%d, want one each", files.deleteCalls, rag.deleteCalls)
	}
	if got, want := *store.order, []string{"deleting", "rag", "file", "deleted"}; !equalStrings(got, want) {
		t.Fatalf("delete order = %#v, want %#v", got, want)
	}
	if len(store.audits) != 1 || store.audits[0].Action != "knowledge_document.delete" {
		t.Fatalf("audits = %#v, want one document delete audit", store.audits)
	}
}

func TestDeleteRAGFailureRetainsDeletingProductAndFile(t *testing.T) {
	store := &deleteStore{document: Document{
		DocumentID: "doc_retry", KnowledgeBaseID: "kb_delete", FileID: 42, Status: ProductStatusActive,
	}, order: &[]string{}}
	files := &deleteFiles{}
	rag := &deleteRAG{err: errors.New("rag unavailable"), order: store.order}
	service, err := NewService(store, files, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	value, err := service.Delete(context.Background(), audit.Metadata{}, "kb_delete", "doc_retry")
	if err == nil || value == nil {
		t.Fatalf("Delete() = %#v, %v, want retained deleting value and error", value, err)
	}
	if value.Status != ProductStatusDeleting || store.document.Status != ProductStatusDeleting {
		t.Fatalf("status = value:%q store:%q, want deleting", value.Status, store.document.Status)
	}
	if files.deleteCalls != 0 || store.markDeletedCalls != 0 {
		t.Fatalf("failed delete cleanup = file:%d markDeleted:%d, want none", files.deleteCalls, store.markDeletedCalls)
	}
}

func TestDeleteWithKeyPropagatesStableCommandKey(t *testing.T) {
	store := &deleteStore{document: Document{
		DocumentID: "doc_delete_key", KnowledgeBaseID: "kb_delete", FileID: 42,
		Status: ProductStatusActive, IndexStatus: IndexStatusSucceeded,
	}, order: &[]string{}}
	files := &deleteFiles{order: store.order}
	rag := &deleteRAG{order: store.order}
	service, err := NewService(store, files, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	if _, err := service.DeleteWithKey(context.Background(), audit.Metadata{}, "kb_delete", "doc_delete_key", "delete-command-1"); err != nil {
		t.Fatalf("DeleteWithKey() error = %v", err)
	}
	if len(rag.deleteKeys) != 1 || rag.deleteKeys[0] != "delete-command-1" {
		t.Fatalf("RAG delete keys = %#v, want stable command key", rag.deleteKeys)
	}
}

func TestDeleteFileCleanupFailureIsStableAndRetryable(t *testing.T) {
	store := &deleteStore{document: Document{
		DocumentID: "doc_file_failure", KnowledgeBaseID: "kb_delete", FileID: 42,
		Status: ProductStatusActive, IndexStatus: IndexStatusSucceeded,
	}, order: &[]string{}}
	files := &deleteFiles{order: store.order, err: errors.New("file service unavailable")}
	service, err := NewService(store, files, &deleteRAG{order: store.order})
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	value, err := service.Delete(context.Background(), audit.Metadata{}, "kb_delete", "doc_file_failure")
	var operationErr *SyncOperationError
	if value == nil || !errors.As(err, &operationErr) {
		t.Fatalf("Delete() = %#v, %v, want structured cleanup error", value, err)
	}
	if operationErr.Code != "KNOWLEDGE_DOCUMENT_FILE_CLEANUP_FAILED" || operationErr.Stage != "delete" || !operationErr.Retryable {
		t.Fatalf("cleanup error = %#v, want stable retryable delete error", operationErr)
	}
	if store.document.Status != ProductStatusDeleting || store.markDeletedCalls != 0 {
		t.Fatalf("state = %q markDeleted=%d, want recoverable deleting state", store.document.Status, store.markDeletedCalls)
	}
}

func TestDeleteCanRetryDeletingRecordAndMissingRAGIsIdempotent(t *testing.T) {
	store := &deleteStore{document: Document{
		DocumentID: "doc_retry", KnowledgeBaseID: "kb_delete", FileID: 42, Status: ProductStatusDeleting,
	}, order: &[]string{}}
	files := &deleteFiles{order: store.order}
	rag := &deleteRAG{order: store.order}
	service, err := NewService(store, files, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	if _, err := service.Delete(context.Background(), audit.Metadata{}, "kb_delete", "doc_retry"); err != nil {
		t.Fatalf("first retry Delete() error = %v", err)
	}
	if _, err := service.Delete(context.Background(), audit.Metadata{}, "kb_delete", "doc_retry"); err != nil {
		t.Fatalf("second retry Delete() error = %v", err)
	}
	if store.document.Status != ProductStatusDeleted || rag.deleteCalls != 1 || files.deleteCalls != 1 {
		t.Fatalf("retries = status:%q rag:%d file:%d, want deleted and one cleanup each", store.document.Status, rag.deleteCalls, files.deleteCalls)
	}
}

func equalStrings(left, right []string) bool {
	if len(left) != len(right) {
		return false
	}
	for i := range left {
		if left[i] != right[i] {
			return false
		}
	}
	return true
}

type deleteStore struct {
	document          Document
	markDeletingCalls int
	markDeletedCalls  int
	audits            []audit.Event
	order             *[]string
}

func (s *deleteStore) FindKnowledgeBase(context.Context, string) (*knowledgebase.KnowledgeBase, error) {
	return &knowledgebase.KnowledgeBase{KnowledgeBaseID: s.document.KnowledgeBaseID, Status: knowledgebase.ProductStatusActive}, nil
}
func (s *deleteStore) FindByIdempotencyKey(context.Context, string, string) (*Document, error) {
	return nil, nil
}
func (s *deleteStore) CreatePending(context.Context, Document) (Document, error) {
	return Document{}, nil
}
func (s *deleteStore) Find(context.Context, string) (*Document, error) { return &s.document, nil }
func (s *deleteStore) FindInKnowledgeBase(context.Context, string, string) (*Document, error) {
	return &s.document, nil
}
func (s *deleteStore) Page(context.Context, string, PageQuery) (Page, error) { return Page{}, nil }
func (s *deleteStore) MarkPending(context.Context, string, SyncFailure) (*Document, error) {
	return &s.document, nil
}
func (s *deleteStore) MarkAccepted(context.Context, string, ragclient.DocumentProjection, audit.Event) (*Document, error) {
	return &s.document, nil
}
func (s *deleteStore) MarkRefreshed(context.Context, string, ragclient.DocumentStatus, time.Time) (*Document, error) {
	return &s.document, nil
}
func (s *deleteStore) MarkRefreshFailure(context.Context, string, SyncFailure, time.Time) (*Document, error) {
	return &s.document, nil
}
func (s *deleteStore) FindForDelete(context.Context, string, string) (*Document, error) {
	return &s.document, nil
}
func (s *deleteStore) MarkDeleting(_ context.Context, _, _ string) (*Document, error) {
	s.markDeletingCalls++
	*s.order = append(*s.order, "deleting")
	if s.document.Status == ProductStatusActive {
		s.document.Status = ProductStatusDeleting
	}
	return &s.document, nil
}
func (s *deleteStore) MarkDeleted(_ context.Context, _ string, event audit.Event) (*Document, error) {
	s.markDeletedCalls++
	*s.order = append(*s.order, "deleted")
	s.document.Status = ProductStatusDeleted
	s.audits = append(s.audits, event)
	return &s.document, nil
}

type deleteFiles struct {
	deleteCalls int
	err         error
	order       *[]string
}

func (f *deleteFiles) UploadReader(context.Context, filemgmt.AuditMetadata, string, string, int64, io.Reader, string, string) (filemgmt.File, error) {
	return filemgmt.File{}, nil
}
func (f *deleteFiles) Open(context.Context, int64, bool) (filemgmt.FileResource, error) {
	return filemgmt.FileResource{Reader: deleteReadCloser{Reader: strings.NewReader("")}}, nil
}
func (f *deleteFiles) Delete(_ context.Context, _ filemgmt.AuditMetadata, _ int64) error {
	f.deleteCalls++
	*f.order = append(*f.order, "file")
	return f.err
}

type deleteRAG struct {
	deleteCalls int
	deleteKeys  []string
	err         error
	order       *[]string
}

func (r *deleteRAG) UploadDocument(context.Context, ragclient.DocumentUpload) (ragclient.DocumentProjection, error) {
	return ragclient.DocumentProjection{}, nil
}
func (r *deleteRAG) GetDocumentStatus(context.Context, string, string) (ragclient.DocumentStatus, error) {
	return ragclient.DocumentStatus{}, nil
}
func (r *deleteRAG) DeleteDocument(context.Context, string, string) error {
	r.deleteCalls++
	*r.order = append(*r.order, "rag")
	return r.err
}

func (r *deleteRAG) DeleteDocumentWithKey(ctx context.Context, knowledgeBaseID, documentID, idempotencyKey string) error {
	r.deleteKeys = append(r.deleteKeys, idempotencyKey)
	return r.DeleteDocument(ctx, knowledgeBaseID, documentID)
}

type deleteReadCloser struct{ *strings.Reader }

func (deleteReadCloser) Close() error { return nil }
