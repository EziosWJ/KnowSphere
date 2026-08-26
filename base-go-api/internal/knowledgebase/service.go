package knowledgebase

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

type Service struct {
	store Store
	rag   RAGClient
	now   func() time.Time
}

func NewService(store Store, rag RAGClient) (*Service, error) {
	if store == nil {
		return nil, errors.New("knowledge base store is required")
	}
	if rag == nil {
		return nil, errors.New("RAG client is required")
	}
	return &Service{store: store, rag: rag, now: time.Now}, nil
}

func (s *Service) Create(ctx context.Context, metadata AuditMetadata, input CreateInput) (*KnowledgeBase, error) {
	input, err := normalizeCreateInput(input)
	if err != nil {
		return nil, err
	}
	id, err := newPrefixedULID("kb_")
	if err != nil {
		return nil, err
	}
	now := s.now().UTC()
	value := KnowledgeBase{
		KnowledgeBaseID:   id,
		Name:              input.Name,
		Description:       input.Description,
		Status:            ProductStatusActive,
		RAGProfileID:      DefaultRAGProfileID,
		RAGProfileVersion: DefaultRAGProfileVersion,
		SyncStatus:        SyncStatusPending,
		CreatedAt:         now,
		UpdatedAt:         now,
	}
	value, err = s.store.Create(ctx, value)
	if err != nil {
		return nil, err
	}
	return s.registerAndMark(ctx, metadata, value, "knowledge_base.create")
}

func (s *Service) List(ctx context.Context, query PageQuery) (Page, error) {
	if query.Page < 1 {
		query.Page = 1
	}
	if query.PageSize < 1 {
		query.PageSize = 20
	}
	if query.PageSize > 100 {
		query.PageSize = 100
	}
	return s.store.Page(ctx, query)
}

func (s *Service) Get(ctx context.Context, id string) (*KnowledgeBase, error) {
	if id == "" {
		return nil, ErrInvalid
	}
	return s.store.Find(ctx, id)
}

// Delete performs the product-side knowledge-base deletion state transition.
// The product preflight rejects every non-deleted document; no cross-service
// cascade is attempted. The RAG projection is removed first, then the product
// record is finalized and audited transactionally by the repository.
func (s *Service) Delete(ctx context.Context, metadata AuditMetadata, id string) (*KnowledgeBase, error) {
	id = strings.TrimSpace(id)
	if id == "" {
		return nil, ErrInvalid
	}
	existing, err := s.store.Find(ctx, id)
	if err != nil {
		return nil, err
	}
	if existing == nil {
		return nil, ErrNotFound
	}
	if existing.Status == ProductStatusDeleted {
		return existing, nil
	}
	deletionStore, ok := s.store.(DeletionStore)
	if !ok {
		return existing, fmt.Errorf("knowledge base deletion store is unavailable")
	}
	occupied, err := deletionStore.HasNonDeletedDocuments(ctx, id)
	if err != nil {
		return existing, err
	}
	if occupied {
		return existing, ErrConflict
	}
	deletionRAG, ok := s.rag.(DeletionRAGClient)
	if !ok {
		return existing, fmt.Errorf("knowledge base deletion RAG client is unavailable")
	}
	if err := deletionRAG.DeleteKnowledgeBase(ctx, id); err != nil {
		failure := syncFailure(err)
		return existing, &SyncOperationError{
			HTTPStatus: syncHTTPStatus(failure.Code),
			Code:       failure.Code,
			Message:    failure.Message,
			Stage:      "delete",
			Cause:      err,
		}
	}
	event := audit.Event{
		Action: "knowledge_base.delete", Resource: "knowledge_base", ResourceID: 0,
		Summary: "删除知识库", Metadata: metadata,
	}
	return deletionStore.MarkDeleted(ctx, id, event)
}

func (s *Service) Update(ctx context.Context, metadata AuditMetadata, id string, input UpdateInput) (*KnowledgeBase, error) {
	input, err := normalizeUpdateInput(input)
	if err != nil {
		return nil, err
	}
	id = strings.TrimSpace(id)
	if id == "" {
		return nil, ErrInvalid
	}
	existing, err := s.store.Find(ctx, id)
	if err != nil {
		return nil, err
	}
	if existing == nil {
		return nil, ErrNotFound
	}
	if input.Name != nil {
		existing.Name = *input.Name
	}
	if input.Description != nil || input.DescriptionSet {
		existing.Description = input.Description
	}
	existing.SyncStatus = SyncStatusPending
	existing.SyncErrorStage, existing.SyncErrorCode, existing.SyncErrorMessage = "", "", ""
	existing.UpdatedAt = s.now().UTC()
	value, err := s.store.Update(ctx, *existing)
	if err != nil {
		return nil, err
	}
	return s.updateAndMark(ctx, metadata, value, "knowledge_base.update")
}

func (s *Service) Retry(ctx context.Context, metadata AuditMetadata, id string) (*KnowledgeBase, error) {
	existing, err := s.store.Find(ctx, id)
	if err != nil {
		return nil, err
	}
	if err := s.store.MarkPending(ctx, id); err != nil {
		return nil, err
	}
	existing.SyncStatus = SyncStatusPending
	existing.SyncErrorStage, existing.SyncErrorCode, existing.SyncErrorMessage = "", "", ""
	return s.updateAndMark(ctx, metadata, *existing, "knowledge_base.sync.retry")
}

func (s *Service) registerAndMark(ctx context.Context, metadata AuditMetadata, value KnowledgeBase, action string) (*KnowledgeBase, error) {
	projection, _, err := s.rag.Register(ctx, toRegistration(value))
	if err != nil {
		return s.markFailed(ctx, value.KnowledgeBaseID, err)
	}
	return s.markSynced(ctx, metadata, value.KnowledgeBaseID, projection, action)
}

func (s *Service) updateAndMark(ctx context.Context, metadata AuditMetadata, value KnowledgeBase, action string) (*KnowledgeBase, error) {
	projection, _, err := s.rag.Update(ctx, toUpdateRequest(value))
	if err != nil {
		return s.markFailed(ctx, value.KnowledgeBaseID, err)
	}
	return s.markSynced(ctx, metadata, value.KnowledgeBaseID, projection, action)
}

func (s *Service) markSynced(ctx context.Context, metadata AuditMetadata, id string, projection ragclient.Projection, action string) (*KnowledgeBase, error) {
	event := audit.Event{
		Action: action, Resource: "knowledge_base", ResourceID: 0,
		Summary: "同步知识库执行投影", Metadata: metadata,
	}
	value, err := s.store.MarkSynced(ctx, id, projection, event)
	if err != nil {
		return nil, err
	}
	return value, nil
}

func (s *Service) markFailed(ctx context.Context, id string, err error) (*KnowledgeBase, error) {
	failure := syncFailure(err)
	value, markErr := s.store.MarkFailed(ctx, id, failure)
	if markErr != nil {
		return nil, markErr
	}
	return value, &SyncOperationError{
		HTTPStatus: syncHTTPStatus(failure.Code),
		Code:       failure.Code,
		Message:    failure.Message,
		Stage:      failure.Stage,
		RequestID:  failure.RequestID,
		Cause:      err,
	}
}

func toRegistration(value KnowledgeBase) ragclient.Registration {
	return ragclient.Registration{
		KnowledgeBaseID: value.KnowledgeBaseID,
		Name:            value.Name,
		Description:     value.Description,
		DefaultRAGProfile: ragclient.ProfileReference{
			ProfileID: value.RAGProfileID,
			Version:   value.RAGProfileVersion,
		},
	}
}

func toUpdateRequest(value KnowledgeBase) ragclient.UpdateRequest {
	return ragclient.UpdateRequest{
		KnowledgeBaseID: value.KnowledgeBaseID,
		Name:            value.Name,
		Description:     value.Description,
	}
}

func syncFailure(err error) SyncFailure {
	var ragErr *ragclient.Error
	if errors.As(err, &ragErr) {
		code := ragErr.Code
		if code == "" {
			code = "RAG_DEPENDENCY_ERROR"
		}
		message := ragErr.Message
		if message == "" {
			message = "RAG 请求失败"
		}
		stage := ragErr.Stage
		if stage == "" {
			stage = "dependency"
		}
		return SyncFailure{Code: code, Message: message, Stage: stage, RequestID: ragErr.RequestID}
	}
	return SyncFailure{Code: "RAG_DEPENDENCY_ERROR", Message: ErrRAGDependency.Error(), Stage: "dependency"}
}

func syncHTTPStatus(code string) int {
	switch code {
	case "KNOWLEDGE_BASE_NOT_FOUND":
		return 404
	case "KNOWLEDGE_BASE_CONFLICT":
		return 409
	case "RAG_PROFILE_NOT_FOUND", "VALIDATION_ERROR":
		return 422
	default:
		return 502
	}
}
