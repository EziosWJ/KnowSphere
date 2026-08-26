package knowledgedocument

import (
	"context"
	"crypto/md5"
	"errors"
	"fmt"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestUploadRetainsPendingDocumentAndOriginalAssetWhenRAGRejects(t *testing.T) {
	files := &fakeFileGateway{asset: filemgmt.File{ID: 41, OriginalName: "guide.md", MimeType: "text/markdown", FileSize: 12}}
	store := &fakeStore{knowledgeBase: knowledgebase.KnowledgeBase{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000",
		Status:          knowledgebase.ProductStatusActive,
	}}
	rag := &fakeRAGClient{err: &ragclient.Error{Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用", Stage: "dependency"}}
	service, err := NewService(store, files, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	created, uploadErr := service.Upload(context.Background(), audit.Metadata{ActorID: 7}, UploadInput{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000",
		Filename:        "guide.md",
		MediaType:       "text/markdown",
		Size:            12,
		Reader:          strings.NewReader("# hello world"),
		IdempotencyKey:  "upload-retry-1",
	})
	if uploadErr == nil {
		t.Fatal("Upload() error = nil, want RAG failure")
	}
	if created == nil || created.DocumentID == "" || !strings.HasPrefix(created.DocumentID, "doc_") {
		t.Fatalf("Upload() document = %#v, want doc_ identity", created)
	}
	if created.IndexStatus != IndexStatusPending {
		t.Fatalf("IndexStatus = %q, want pending", created.IndexStatus)
	}
	if created.SyncErrorCode != "RAG_DEPENDENCY_UNAVAILABLE" {
		t.Fatalf("SyncErrorCode = %q, want stable RAG code", created.SyncErrorCode)
	}
	if files.uploads != 1 || files.deleted != 0 {
		t.Fatalf("file gateway uploads=%d deleted=%d, want retained original asset", files.uploads, files.deleted)
	}

	rag.err = nil
	retried, retryErr := service.Retry(
		context.Background(), audit.Metadata{ActorID: 7}, created.KnowledgeBaseID, created.DocumentID,
	)
	if retryErr != nil {
		t.Fatalf("Retry() error = %v", retryErr)
	}
	if retried.DocumentID != created.DocumentID || retried.FileID != 41 {
		t.Fatalf("Retry() document = %#v, want stable identity and file", retried)
	}
	if retried.IndexStatus != IndexStatusQueued {
		t.Fatalf("Retry() IndexStatus = %q, want queued", retried.IndexStatus)
	}
	if len(rag.requests) != 2 || rag.requests[0].DocumentID != rag.requests[1].DocumentID || rag.requests[0].IdempotencyKey != rag.requests[1].IdempotencyKey {
		t.Fatalf("RAG requests = %#v, want same document and idempotency identity on retry", rag.requests)
	}
	if len(store.audits) != 1 || store.audits[0].Action != "knowledge_document.upload" {
		t.Fatalf("audits = %#v, want one successful upload audit", store.audits)
	}
}

func TestRetryFailedDocumentCreatesRAGReindex(t *testing.T) {
	const knowledgeBaseID = "kb_retry_failed"
	const documentID = "doc_retry_failed"
	store := &fakeStore{documents: map[string]Document{
		documentID: {
			DocumentID: documentID, KnowledgeBaseID: knowledgeBaseID,
			FileID: 41, OriginalName: "guide.md", MimeType: "text/markdown", FileSize: 12,
			Status: ProductStatusActive, IndexStatus: IndexStatusFailed,
		},
	}}
	rag := &fakeRAGClient{}
	service, err := NewService(store, &fakeFileGateway{asset: filemgmt.File{ID: 41}}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	retried, err := service.Retry(context.Background(), audit.Metadata{ActorID: 7}, knowledgeBaseID, documentID)
	if err != nil {
		t.Fatalf("Retry() error = %v", err)
	}
	if retried.IndexStatus != IndexStatusQueued {
		t.Fatalf("Retry() IndexStatus = %q, want queued", retried.IndexStatus)
	}
	if len(rag.reindexes) != 1 || rag.reindexes[0] != documentID {
		t.Fatalf("RAG reindexes = %#v, want [%q]", rag.reindexes, documentID)
	}
	if len(rag.requests) != 0 {
		t.Fatalf("RAG uploads = %#v, want no upload reuse", rag.requests)
	}
}

func TestRetryFailedDocumentPropagatesStableCommandKeyAndRequestID(t *testing.T) {
	const knowledgeBaseID = "kb_retry_key"
	const documentID = "doc_retry_key"
	store := &fakeStore{documents: map[string]Document{
		documentID: {
			DocumentID: documentID, KnowledgeBaseID: knowledgeBaseID,
			Status: ProductStatusActive, IndexStatus: IndexStatusFailed,
		},
	}}
	rag := &fakeRAGClient{}
	service, err := NewService(store, &fakeFileGateway{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	ctx := platformhttp.ContextWithRequestID(context.Background(), "req-reindex-key")
	_, err = service.RetryWithKey(ctx, audit.Metadata{}, knowledgeBaseID, documentID, "retry-command-1")
	if err != nil {
		t.Fatalf("RetryWithKey() error = %v", err)
	}
	if len(rag.reindexKeys) != 1 || rag.reindexKeys[0] != "retry-command-1" {
		t.Fatalf("RAG reindex keys = %#v, want stable command key", rag.reindexKeys)
	}
}

func TestRetryRejectsDocumentOutsidePathKnowledgeBase(t *testing.T) {
	store := &fakeStore{documents: map[string]Document{
		"doc_owned": {
			DocumentID: "doc_owned", KnowledgeBaseID: "kb_owner",
			Status: ProductStatusActive, IndexStatus: IndexStatusPending,
		},
	}}
	service, err := NewService(store, &fakeFileGateway{}, &fakeRAGClient{})
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	_, err = service.Retry(context.Background(), audit.Metadata{}, "kb_other", "doc_owned")
	if !errors.Is(err, ErrNotFound) {
		t.Fatalf("Retry() error = %v, want ErrNotFound for cross-KB document", err)
	}
}

func TestRefreshPersistsLatestRAGExecutionProjection(t *testing.T) {
	const documentID = "doc_status"
	const knowledgeBaseID = "kb_status"
	store := &fakeStore{
		knowledgeBase: knowledgebase.KnowledgeBase{
			KnowledgeBaseID: knowledgeBaseID,
			Status:          knowledgebase.ProductStatusActive,
		},
		documents: map[string]Document{
			documentID: {
				DocumentID:      documentID,
				KnowledgeBaseID: knowledgeBaseID,
				Status:          ProductStatusActive,
				IndexStatus:     IndexStatusQueued,
				OriginalName:    "guide.md",
				MimeType:        "text/markdown",
				FileSize:        12,
				FileMD5:         fmt.Sprintf("%x", md5.Sum([]byte("# hello world"))),
				IdempotencyKey:  "status-key",
				Metadata:        `{}`,
			},
		},
	}
	rag := &fakeRAGClient{
		status: ragclient.DocumentStatus{
			DocumentID:         documentID,
			KnowledgeBaseID:    knowledgeBaseID,
			Status:             IndexStatusSucceeded,
			ActiveIndexVersion: intPointer(3),
			IndexVersion: ragclient.IndexVersionStatus{
				Version:    3,
				Status:     IndexStatusSucceeded,
				ChunkCount: intPointer(18),
			},
			IndexJob: ragclient.IndexJobStatus{
				JobID:    "job_status",
				Status:   IndexStatusSucceeded,
				Attempts: 2,
			},
		},
	}
	service, err := NewService(store, &fakeFileGateway{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	refreshed, refreshErr := service.Refresh(context.Background(), audit.Metadata{}, knowledgeBaseID, documentID)
	if refreshErr != nil {
		t.Fatalf("Refresh() error = %v", refreshErr)
	}
	if refreshed.IndexStatus != IndexStatusSucceeded {
		t.Fatalf("IndexStatus = %q, want succeeded", refreshed.IndexStatus)
	}
	if refreshed.RAGIndexVersion == nil || *refreshed.RAGIndexVersion != 3 {
		t.Fatalf("RAGIndexVersion = %#v, want 3", refreshed.RAGIndexVersion)
	}
	if refreshed.RAGChunkCount == nil || *refreshed.RAGChunkCount != 18 {
		t.Fatalf("RAGChunkCount = %#v, want 18", refreshed.RAGChunkCount)
	}
	if refreshed.RAGJobID != "job_status" || refreshed.RAGAttempts != 2 {
		t.Fatalf("job projection = (%q, %d), want job_status/2", refreshed.RAGJobID, refreshed.RAGAttempts)
	}
	if refreshed.LastRefreshedAt == nil {
		t.Fatal("LastRefreshedAt = nil, want refresh timestamp")
	}
}

func TestRefreshFailureRetainsLastKnownStatusAndExposesRefreshError(t *testing.T) {
	const documentID = "doc_refresh_failure"
	const knowledgeBaseID = "kb_status"
	store := &fakeStore{
		knowledgeBase: knowledgebase.KnowledgeBase{KnowledgeBaseID: knowledgeBaseID, Status: knowledgebase.ProductStatusActive},
		documents: map[string]Document{
			documentID: {
				DocumentID: documentID, KnowledgeBaseID: knowledgeBaseID,
				Status: ProductStatusActive, IndexStatus: IndexStatusRunning,
			},
		},
	}
	rag := &fakeRAGClient{err: &ragclient.Error{
		Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用", Stage: "dependency", Retryable: true,
	}}
	service, err := NewService(store, &fakeFileGateway{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	value, refreshErr := service.Refresh(context.Background(), audit.Metadata{}, knowledgeBaseID, documentID)
	if refreshErr == nil {
		t.Fatal("Refresh() error = nil, want dependency failure")
	}
	if value == nil || value.IndexStatus != IndexStatusRunning {
		t.Fatalf("value = %#v, want last running status", value)
	}
	var operationErr *SyncOperationError
	if !errors.As(refreshErr, &operationErr) || operationErr.Stage != "refresh" || !operationErr.Retryable {
		t.Fatalf("refresh error = %#v, want refresh stage", refreshErr)
	}
	if value.LastRefreshedAt == nil || value.SyncErrorCode != "RAG_DEPENDENCY_UNAVAILABLE" {
		t.Fatalf("refresh projection = %#v, want observable failure", value)
	}
}

func TestRefreshProjectsWorkerFailureAsFailedExecution(t *testing.T) {
	const documentID = "doc_worker_failure"
	const knowledgeBaseID = "kb_status"
	store := &fakeStore{
		knowledgeBase: knowledgebase.KnowledgeBase{KnowledgeBaseID: knowledgeBaseID, Status: knowledgebase.ProductStatusActive},
		documents: map[string]Document{
			documentID: {
				DocumentID: documentID, KnowledgeBaseID: knowledgeBaseID,
				Status: ProductStatusActive, IndexStatus: IndexStatusSucceeded,
				RAGIndexVersion: intPointer(1), RAGChunkCount: intPointer(12),
			},
		},
	}
	rag := &fakeRAGClient{status: ragclient.DocumentStatus{
		DocumentID: documentID, KnowledgeBaseID: knowledgeBaseID, Status: IndexStatusSucceeded,
		ActiveIndexVersion: intPointer(1), ActiveChunkCount: intPointer(12),
		IndexVersion: ragclient.IndexVersionStatus{Version: 2, Status: IndexStatusFailed},
		IndexJob: ragclient.IndexJobStatus{
			JobID: "job_worker_failure", Status: IndexStatusFailed, Attempts: 3,
			Error: &ragclient.StatusError{Code: "DOCUMENT_PARSE_FAILED", Stage: "worker", Message: "文档解析失败"},
		},
	}}
	service, err := NewService(store, &fakeFileGateway{}, rag)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	value, refreshErr := service.Refresh(context.Background(), audit.Metadata{}, knowledgeBaseID, documentID)
	if refreshErr != nil {
		t.Fatalf("Refresh() error = %v, want successful status read", refreshErr)
	}
	if value.IndexStatus != IndexStatusFailed || value.SyncErrorStage != "worker" || value.SyncErrorCode != "DOCUMENT_PARSE_FAILED" {
		t.Fatalf("worker failure projection = %#v, want failed/worker/DOCUMENT_PARSE_FAILED", value)
	}
	if value.RAGIndexVersion == nil || *value.RAGIndexVersion != 1 || value.RAGChunkCount == nil || *value.RAGChunkCount != 12 {
		t.Fatalf("active projection = %#v, want prior active version 1 with 12 chunks", value)
	}
}

func intPointer(value int) *int { return &value }

func TestUploadSameIdempotencyKeyWithDifferentContentConflicts(t *testing.T) {
	files := &fakeFileGateway{asset: filemgmt.File{ID: 42, OriginalName: "guide.md", MimeType: "text/markdown"}}
	store := &fakeStore{knowledgeBase: knowledgebase.KnowledgeBase{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000",
		Status:          knowledgebase.ProductStatusActive,
	}}
	service, err := NewService(store, files, &fakeRAGClient{})
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	if _, err = service.Upload(context.Background(), audit.Metadata{}, UploadInput{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000", Filename: "guide.md", MediaType: "text/markdown",
		Size: 12, Reader: strings.NewReader("# hello world"), IdempotencyKey: "same-key",
	}); err != nil {
		t.Fatalf("first Upload() error = %v", err)
	}
	_, err = service.Upload(context.Background(), audit.Metadata{}, UploadInput{
		KnowledgeBaseID: "kb_01J5P1D5DOC000000000000", Filename: "guide.md", MediaType: "text/markdown",
		Size: 12, Reader: strings.NewReader("# hello worlx"), IdempotencyKey: "same-key",
	})
	if !errors.Is(err, ErrConflict) {
		t.Fatalf("second Upload() error = %v, want stable conflict", err)
	}
	if len(store.documents) != 1 || files.deleted != 1 {
		t.Fatalf("documents=%d deleted_assets=%d, want one document and compensated duplicate", len(store.documents), files.deleted)
	}
}

func TestConcurrentEquivalentUploadReusesWinnerAfterUniqueConflict(t *testing.T) {
	content := "# hello world"
	existing := Document{
		DocumentID: "doc_existing", KnowledgeBaseID: "kb_01J5P1D5DOC000000000000",
		OriginalName: "guide.md", MimeType: "text/markdown", FileSize: int64(len(content)),
		FileMD5: fmt.Sprintf("%x", md5.Sum([]byte(content))), IdempotencyKey: "same-key",
	}
	store := &fakeStore{
		knowledgeBase: knowledgebase.KnowledgeBase{
			KnowledgeBaseID: existing.KnowledgeBaseID,
			Status:          knowledgebase.ProductStatusActive,
		},
		documents:           map[string]Document{existing.DocumentID: existing},
		hideFirstIdempotent: true,
		createErr:           ErrConflict,
	}
	files := &fakeFileGateway{asset: filemgmt.File{ID: 99}}
	service, err := NewService(store, files, &fakeRAGClient{})
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}

	result, err := service.Upload(context.Background(), audit.Metadata{}, UploadInput{
		KnowledgeBaseID: existing.KnowledgeBaseID,
		Filename:        existing.OriginalName,
		MediaType:       existing.MimeType,
		Size:            existing.FileSize,
		Reader:          strings.NewReader(content),
		IdempotencyKey:  existing.IdempotencyKey,
	})
	if err != nil {
		t.Fatalf("Upload() error = %v", err)
	}
	if result.DocumentID != existing.DocumentID || files.deleted != 1 {
		t.Fatalf("result=%#v deleted=%d, want winning document and duplicate asset cleanup", result, files.deleted)
	}
}

type fakeFileGateway struct {
	asset   filemgmt.File
	uploads int
	deleted int
}

func (f *fakeFileGateway) UploadReader(_ context.Context, _ filemgmt.AuditMetadata, name, mimeType string, _ int64, reader io.Reader, _ string, _ string) (filemgmt.File, error) {
	f.uploads++
	content, err := io.ReadAll(reader)
	if err != nil {
		return filemgmt.File{}, err
	}
	asset := f.asset
	asset.OriginalName, asset.MimeType, asset.FileSize = name, mimeType, int64(len(content))
	asset.FileMD5 = fmt.Sprintf("%x", md5.Sum(content))
	return asset, nil
}

func (f *fakeFileGateway) Open(context.Context, int64, bool) (filemgmt.FileResource, error) {
	return filemgmt.FileResource{File: f.asset, Reader: readSeekCloser{Reader: strings.NewReader("# hello world")}}, nil
}

func (f *fakeFileGateway) Delete(context.Context, filemgmt.AuditMetadata, int64) error {
	f.deleted++
	return nil
}

type fakeStore struct {
	knowledgeBase       knowledgebase.KnowledgeBase
	documents           map[string]Document
	audits              []audit.Event
	createErr           error
	hideFirstIdempotent bool
	idempotencyFinds    int
}

func (f *fakeStore) FindKnowledgeBase(context.Context, string) (*knowledgebase.KnowledgeBase, error) {
	return &f.knowledgeBase, nil
}

func (f *fakeStore) FindByIdempotencyKey(_ context.Context, knowledgeBaseID, key string) (*Document, error) {
	f.idempotencyFinds++
	if f.hideFirstIdempotent && f.idempotencyFinds == 1 {
		return nil, nil
	}
	for _, document := range f.documents {
		if document.KnowledgeBaseID == knowledgeBaseID && document.IdempotencyKey == key {
			copy := document
			return &copy, nil
		}
	}
	return nil, nil
}

func (f *fakeStore) Create(context.Context, Document) (Document, error) {
	return Document{}, errors.New("not implemented")
}

func (f *fakeStore) CreatePending(_ context.Context, document Document) (Document, error) {
	if f.createErr != nil {
		return Document{}, f.createErr
	}
	if f.documents == nil {
		f.documents = map[string]Document{}
	}
	f.documents[document.DocumentID] = document
	return document, nil
}

func (f *fakeStore) Find(_ context.Context, id string) (*Document, error) {
	document, ok := f.documents[id]
	if !ok {
		return nil, ErrNotFound
	}
	return &document, nil
}

func (f *fakeStore) FindInKnowledgeBase(_ context.Context, knowledgeBaseID, id string) (*Document, error) {
	document, ok := f.documents[id]
	if !ok || document.KnowledgeBaseID != knowledgeBaseID || document.Status == ProductStatusDeleted {
		return nil, ErrNotFound
	}
	return &document, nil
}

func (f *fakeStore) Page(_ context.Context, knowledgeBaseID string, query PageQuery) (Page, error) {
	records := make([]Document, 0)
	for _, document := range f.documents {
		if document.KnowledgeBaseID == knowledgeBaseID && document.Status != ProductStatusDeleted {
			records = append(records, document)
		}
	}
	return Page{Records: records, Total: int64(len(records)), Page: query.Page, PageSize: query.PageSize}, nil
}

func (f *fakeStore) MarkPending(_ context.Context, id string, failure SyncFailure) (*Document, error) {
	document := f.documents[id]
	document.IndexStatus = IndexStatusPending
	document.SyncErrorStage, document.SyncErrorCode, document.SyncErrorMessage = failure.Stage, failure.Code, failure.Message
	f.documents[id] = document
	return &document, nil
}

func (f *fakeStore) MarkAccepted(_ context.Context, id string, projection ragclient.DocumentProjection, event audit.Event) (*Document, error) {
	document := f.documents[id]
	document.IndexStatus = projection.Status
	document.RAGJobID = projection.IndexJob.JobID
	version := projection.IndexVersion.Version
	document.RAGIndexVersion = &version
	document.SyncErrorStage, document.SyncErrorCode, document.SyncErrorMessage = "", "", ""
	f.documents[id] = document
	f.audits = append(f.audits, event)
	return &document, nil
}

func (f *fakeStore) MarkRefreshed(_ context.Context, id string, projection ragclient.DocumentStatus, refreshedAt time.Time) (*Document, error) {
	document := f.documents[id]
	document.IndexStatus = executionStatus(projection)
	document.RAGIndexVersion = projection.ActiveIndexVersion
	if projection.ActiveChunkCount != nil {
		document.RAGChunkCount = projection.ActiveChunkCount
	} else if projection.ActiveIndexVersion == nil {
		document.RAGChunkCount = nil
	} else if *projection.ActiveIndexVersion == projection.IndexVersion.Version && projection.IndexVersion.ChunkCount != nil {
		document.RAGChunkCount = projection.IndexVersion.ChunkCount
	}
	document.RAGJobID = projection.IndexJob.JobID
	document.RAGAttempts = projection.IndexJob.Attempts
	document.RAGQueuedAt = projection.IndexJob.QueuedAt
	document.RAGStartedAt = projection.IndexJob.StartedAt
	document.RAGFinishedAt = projection.IndexJob.FinishedAt
	document.LastRefreshedAt = &refreshedAt
	document.SyncErrorStage, document.SyncErrorCode, document.SyncErrorMessage = "", "", ""
	if projection.IndexJob.Error != nil {
		document.SyncErrorStage = projection.IndexJob.Error.Stage
		document.SyncErrorCode = projection.IndexJob.Error.Code
		document.SyncErrorMessage = projection.IndexJob.Error.Message
	}
	f.documents[id] = document
	return &document, nil
}

func (f *fakeStore) MarkRefreshFailure(_ context.Context, id string, failure SyncFailure, refreshedAt time.Time) (*Document, error) {
	document := f.documents[id]
	document.LastRefreshedAt = &refreshedAt
	document.SyncErrorStage, document.SyncErrorCode, document.SyncErrorMessage = failure.Stage, failure.Code, failure.Message
	f.documents[id] = document
	return &document, nil
}

type fakeRAGClient struct {
	err         error
	requests    []ragclient.DocumentUpload
	reindexes   []string
	reindexKeys []string
	status      ragclient.DocumentStatus
}

func (f *fakeRAGClient) UploadDocument(_ context.Context, request ragclient.DocumentUpload) (ragclient.DocumentProjection, error) {
	f.requests = append(f.requests, request)
	if f.err != nil {
		return ragclient.DocumentProjection{}, f.err
	}
	return ragclient.DocumentProjection{
		DocumentID:      request.DocumentID,
		KnowledgeBaseID: request.KnowledgeBaseID,
		Status:          IndexStatusQueued,
		IndexVersion:    ragclient.IndexVersion{Version: 1},
		IndexJob:        ragclient.IndexJob{JobID: "job_01J5P1D5DOC000000000000"},
	}, nil
}

func (f *fakeRAGClient) GetDocumentStatus(context.Context, string, string) (ragclient.DocumentStatus, error) {
	if f.err != nil {
		return ragclient.DocumentStatus{}, f.err
	}
	return f.status, nil
}

func (f *fakeRAGClient) ReindexDocument(_ context.Context, knowledgeBaseID, documentID string) (ragclient.DocumentProjection, error) {
	f.reindexes = append(f.reindexes, documentID)
	if f.err != nil {
		return ragclient.DocumentProjection{}, f.err
	}
	return ragclient.DocumentProjection{
		DocumentID: documentID, KnowledgeBaseID: knowledgeBaseID, Status: IndexStatusQueued,
		IndexVersion: ragclient.IndexVersion{Version: 2},
		IndexJob:     ragclient.IndexJob{JobID: "job_reindex"},
	}, nil
}

func (f *fakeRAGClient) ReindexDocumentWithKey(ctx context.Context, knowledgeBaseID, documentID, idempotencyKey string) (ragclient.DocumentProjection, error) {
	f.reindexKeys = append(f.reindexKeys, idempotencyKey)
	return f.ReindexDocument(ctx, knowledgeBaseID, documentID)
}

type readSeekCloser struct{ *strings.Reader }

func (readSeekCloser) Close() error { return nil }
