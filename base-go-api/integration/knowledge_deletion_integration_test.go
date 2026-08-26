//go:build integration

package integration

import (
	"context"
	"errors"
	"io"
	"os/exec"
	"strings"
	"testing"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgedocument"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestKnowledgeDeletionStateMachinesUsePostgres(t *testing.T) {
	if _, err := exec.LookPath("docker"); err != nil {
		t.Skip("Docker is required for PostgreSQL integration tests")
	}
	temporary := startPostgres(t)
	runMigrations(t, projectRoot(t), temporary.dsn)
	database := openTemporaryDatabase(t, temporary.dsn)
	defer func() { _ = database.Close() }()

	const (
		knowledgeBaseID = "kb_delete_integration"
		documentID      = "doc_delete_integration"
		filePath        = "/tmp/knowsphere-delete-integration.md"
	)
	if err := database.GORM.Exec(
		`INSERT INTO knowledge_base (knowledge_base_id, name, status, rag_profile_id, rag_profile_version, sync_status)
		 VALUES (?, ?, 'active', 'profile_delete', 1, 'succeeded')`,
		knowledgeBaseID, "删除状态机集成测试",
	).Error; err != nil {
		t.Fatalf("insert knowledge base: %v", err)
	}
	if err := database.GORM.Exec(
		`INSERT INTO sys_file (original_name, storage_name, file_size, file_md5, storage_path, status, deleted)
		 VALUES ('guide.md', 'delete-guide.md', 12, ?, ?, 1, 0)`,
		strings.Repeat("a", 32), filePath,
	).Error; err != nil {
		t.Fatalf("insert source file: %v", err)
	}
	var fileID int64
	if err := database.GORM.Table("sys_file").Where("storage_path = ?", filePath).Pluck("id", &fileID).Error; err != nil {
		t.Fatalf("load source file: %v", err)
	}
	if err := database.GORM.Exec(
		`INSERT INTO knowledge_document (document_id, knowledge_base_id, file_id, original_name, mime_type, file_size, file_md5, metadata, idempotency_key)
		 VALUES (?, ?, ?, 'guide.md', 'text/markdown', 12, ?, '{}', 'delete-integration')`,
		documentID, knowledgeBaseID, fileID, strings.Repeat("a", 32),
	).Error; err != nil {
		t.Fatalf("insert knowledge document: %v", err)
	}

	docRepository := knowledgedocument.NewRepository(database.GORM)
	fileService, err := filemgmt.NewService(
		filemgmt.NewRepository(database.GORM),
		integrationDeleteStorage{},
	)
	if err != nil {
		t.Fatalf("create file service: %v", err)
	}
	rag := &integrationDeleteRAG{documentErr: errors.New("lost delete response")}
	docService, err := knowledgedocument.NewService(docRepository, fileService, rag)
	if err != nil {
		t.Fatalf("create document service: %v", err)
	}
	knowledgeBaseRepository := knowledgebase.NewRepository(database.GORM)
	knowledgeBaseService, err := knowledgebase.NewService(knowledgeBaseRepository, rag)
	if err != nil {
		t.Fatalf("create knowledge base service: %v", err)
	}
	value, err := docService.Delete(context.Background(), audit.Metadata{}, knowledgeBaseID, documentID)
	if err == nil || value == nil || value.Status != knowledgedocument.ProductStatusDeleting {
		t.Fatalf("lost response Delete() = %#v, %v, want deleting retained with error", value, err)
	}
	if _, err := knowledgeBaseService.Delete(context.Background(), audit.Metadata{}, knowledgeBaseID); !errors.Is(err, knowledgebase.ErrConflict) {
		t.Fatalf("non-empty knowledge base Delete() error = %v, want conflict without RAG call", err)
	}
	if rag.knowledgeBaseDeletes != 0 {
		t.Fatalf("non-empty knowledge base RAG delete calls = %d, want 0", rag.knowledgeBaseDeletes)
	}
	value, err = docService.Delete(context.Background(), audit.Metadata{}, knowledgeBaseID, documentID)
	if err != nil || value == nil || value.Status != knowledgedocument.ProductStatusDeleted {
		t.Fatalf("retry Delete() = %#v, %v, want deleted", value, err)
	}
	value, err = docService.Delete(context.Background(), audit.Metadata{}, knowledgeBaseID, documentID)
	if err != nil || value == nil || value.Status != knowledgedocument.ProductStatusDeleted {
		t.Fatalf("repeat Delete() = %#v, %v, want idempotent deleted", value, err)
	}
	if rag.documentDeletes != 2 {
		t.Fatalf("RAG document delete calls = %d, want failed attempt plus retry", rag.documentDeletes)
	}
	var fileDeleted int
	if err := database.GORM.Table("sys_file").Where("id = ?", fileID).Pluck("deleted", &fileDeleted).Error; err != nil {
		t.Fatalf("load deleted file: %v", err)
	}
	var textualStatus string
	if err := database.GORM.Table("knowledge_document").Where("document_id = ?", documentID).Pluck("status", &textualStatus).Error; err != nil {
		t.Fatalf("load textual document status: %v", err)
	}
	if textualStatus != knowledgedocument.ProductStatusDeleted || fileDeleted != 1 {
		t.Fatalf("final product state = document:%q file_deleted:%d, want deleted/1", textualStatus, fileDeleted)
	}

	if _, err := knowledgeBaseService.Delete(context.Background(), audit.Metadata{}, knowledgeBaseID); err != nil {
		t.Fatalf("empty-after-document knowledge base Delete() error = %v", err)
	}

	const emptyKnowledgeBaseID = "kb_empty_delete_integration"
	if err := database.GORM.Exec(
		`INSERT INTO knowledge_base (knowledge_base_id, name, status, rag_profile_id, rag_profile_version, sync_status)
		 VALUES (?, ?, 'active', 'profile_delete', 1, 'succeeded')`,
		emptyKnowledgeBaseID, "空库删除状态机集成测试",
	).Error; err != nil {
		t.Fatalf("insert empty knowledge base: %v", err)
	}
	knowledgeBaseDeletesBeforeEmpty := rag.knowledgeBaseDeletes
	if _, err := knowledgeBaseService.Delete(context.Background(), audit.Metadata{}, emptyKnowledgeBaseID); err != nil {
		t.Fatalf("empty knowledge base Delete() error = %v", err)
	}
	knowledgeBaseDeletesAfterFirst := rag.knowledgeBaseDeletes
	if knowledgeBaseDeletesAfterFirst != knowledgeBaseDeletesBeforeEmpty+1 {
		t.Fatalf("RAG knowledge base delete calls after first empty delete = %d, want baseline + 1 (%d)", knowledgeBaseDeletesAfterFirst, knowledgeBaseDeletesBeforeEmpty+1)
	}
	if _, err := knowledgeBaseService.Delete(context.Background(), audit.Metadata{}, emptyKnowledgeBaseID); err != nil {
		t.Fatalf("empty knowledge base repeat Delete() error = %v", err)
	}
	if rag.knowledgeBaseDeletes != knowledgeBaseDeletesAfterFirst {
		t.Fatalf("RAG empty knowledge base repeat delete calls = %d, want unchanged at %d", rag.knowledgeBaseDeletes, knowledgeBaseDeletesAfterFirst)
	}
}

type integrationDeleteRAG struct {
	documentErr          error
	documentDeletes      int
	knowledgeBaseDeletes int
}

func (r *integrationDeleteRAG) Register(context.Context, ragclient.Registration) (ragclient.Projection, bool, error) {
	return ragclient.Projection{}, false, nil
}
func (r *integrationDeleteRAG) Update(context.Context, ragclient.UpdateRequest) (ragclient.Projection, bool, error) {
	return ragclient.Projection{}, false, nil
}
func (r *integrationDeleteRAG) UploadDocument(context.Context, ragclient.DocumentUpload) (ragclient.DocumentProjection, error) {
	return ragclient.DocumentProjection{}, nil
}
func (r *integrationDeleteRAG) GetDocumentStatus(context.Context, string, string) (ragclient.DocumentStatus, error) {
	return ragclient.DocumentStatus{}, nil
}
func (r *integrationDeleteRAG) DeleteDocument(context.Context, string, string) error {
	r.documentDeletes++
	if r.documentErr != nil {
		err := r.documentErr
		r.documentErr = nil
		return err
	}
	return nil
}
func (r *integrationDeleteRAG) DeleteKnowledgeBase(context.Context, string) error {
	r.knowledgeBaseDeletes++
	return nil
}

// File deletion is exercised through the real file repository transaction;
// physical retention remains the existing file policy and is irrelevant here.
type integrationDeleteStorage struct{}

func (integrationDeleteStorage) Save(context.Context, string, io.Reader) (filemgmt.StoredFile, error) {
	return filemgmt.StoredFile{}, errors.New("not used")
}
func (integrationDeleteStorage) Open(context.Context, string) (io.ReadSeekCloser, error) {
	return nil, errors.New("not used")
}
func (integrationDeleteStorage) Remove(context.Context, string) error { return nil }
