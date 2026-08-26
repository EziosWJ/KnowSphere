package knowledgebase

import (
	"context"
	"errors"
	"testing"
	"time"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

func TestTrialServicePreflightsEveryKnowledgeBaseBeforeCallingRAG(t *testing.T) {
	store := &trialStore{items: map[string]*KnowledgeBase{
		"kb_ready": {
			KnowledgeBaseID:       "kb_ready",
			Status:                ProductStatusActive,
			SyncStatus:            SyncStatusSucceeded,
			RAGActiveIndexVersion: 1,
		},
		"kb_pending": {
			KnowledgeBaseID: "kb_pending",
			Status:          ProductStatusActive,
			SyncStatus:      SyncStatusPending,
		},
	}}
	rag := &trialRAG{}
	service, err := NewTrialService(store, rag)
	if err != nil {
		t.Fatalf("NewTrialService() error = %v", err)
	}

	_, err = service.Ask(context.Background(), TrialInput{
		Query:            "问题",
		KnowledgeBaseIDs: []string{"kb_ready", "kb_missing", "kb_pending"},
	})
	var rejected *TrialRejectedError
	if !errors.As(err, &rejected) {
		t.Fatalf("Ask() error = %T %v, want TrialRejectedError", err, err)
	}
	if rejected.Stage != "preflight" || rejected.Code != "KNOWLEDGE_BASE_NOT_READY" {
		t.Fatalf("rejection = %#v, want stable preflight code", rejected)
	}
	if got, want := rejected.ProblemIDs, []string{"kb_missing", "kb_pending"}; !sameStrings(got, want) {
		t.Fatalf("problem IDs = %#v, want %#v", got, want)
	}
	if rag.calls != 0 {
		t.Fatalf("RAG calls = %d, want all-or-nothing preflight", rag.calls)
	}
}

func TestTrialServiceReturnsRAGResultAfterSuccessfulAllKnowledgeBasePreflight(t *testing.T) {
	store := &trialStore{items: map[string]*KnowledgeBase{
		"kb_a": {KnowledgeBaseID: "kb_a", Status: ProductStatusActive, SyncStatus: SyncStatusSucceeded, RAGActiveIndexVersion: 2},
		"kb_b": {KnowledgeBaseID: "kb_b", Status: ProductStatusActive, SyncStatus: SyncStatusSucceeded, RAGActiveIndexVersion: 3},
	}}
	rag := &trialRAG{result: ragclient.ChatResponse{RequestID: "req_trial", Status: "answered", Answer: "答案"}}
	service, err := NewTrialService(store, rag)
	if err != nil {
		t.Fatalf("NewTrialService() error = %v", err)
	}

	result, err := service.Ask(
		platformhttp.ContextWithRequestID(context.Background(), "req_trial"),
		TrialInput{Query: "问题", KnowledgeBaseIDs: []string{"kb_a", "kb_b"}},
	)
	if err != nil {
		t.Fatalf("Ask() error = %v", err)
	}
	if result.RequestID != "req_trial" || result.Answer != "答案" || rag.calls != 1 {
		t.Fatalf("result = %#v, calls=%d, want RAG result and one call", result, rag.calls)
	}
	if got := rag.lastRequest.KnowledgeBaseIDs; len(got) != 2 || got[0] != "kb_a" || got[1] != "kb_b" {
		t.Fatalf("RAG knowledge bases = %#v, want both selected IDs", got)
	}
}

func TestTrialServiceUsesConfiguredBudgetAndForcesNonDebugRequest(t *testing.T) {
	store := &trialStore{items: map[string]*KnowledgeBase{
		"kb_a": {KnowledgeBaseID: "kb_a", Status: ProductStatusActive, SyncStatus: SyncStatusSucceeded, RAGActiveIndexVersion: 1},
	}}
	rag := &trialRAG{result: ragclient.ChatResponse{RequestID: "req_budget", Status: "answered", Answer: "答案"}}
	service, err := NewTrialService(store, rag, TrialServiceConfig{RequestBudget: time.Second, CleanupMargin: 100 * time.Millisecond})
	if err != nil {
		t.Fatalf("NewTrialService() error = %v", err)
	}
	ctx := platformhttp.ContextWithRequestID(context.Background(), "req_budget")
	if _, err := service.Ask(ctx, TrialInput{Query: "问题", KnowledgeBaseIDs: []string{"kb_a"}, Debug: true}); err != nil {
		t.Fatalf("Ask() error = %v", err)
	}
	if rag.lastRequest.Debug {
		t.Fatal("trial request debug = true, want product trial to force debug=false")
	}
	deadline, ok := rag.lastContextDeadline()
	if !ok {
		t.Fatal("trial RAG context has no configured deadline")
	}
	if remaining := time.Until(deadline); remaining < 0 || remaining > 950*time.Millisecond {
		t.Fatalf("trial RAG deadline has no cleanup margin: remaining=%s", remaining)
	}
}

func TestTrialServiceAcceptsExplicitZeroCleanupMargin(t *testing.T) {
	store := &trialStore{items: map[string]*KnowledgeBase{
		"kb_a": {KnowledgeBaseID: "kb_a", Status: ProductStatusActive, SyncStatus: SyncStatusSucceeded, RAGActiveIndexVersion: 1},
	}}
	rag := &trialRAG{result: ragclient.ChatResponse{RequestID: "req_no_cleanup", Status: "answered", Answer: "答案"}}
	service, err := NewTrialService(store, rag, TrialServiceConfig{RequestBudget: time.Second, CleanupMargin: 0})
	if err != nil {
		t.Fatalf("NewTrialService() error = %v", err)
	}
	if _, err := service.Ask(context.Background(), TrialInput{Query: "问题", KnowledgeBaseIDs: []string{"kb_a"}}); err != nil {
		t.Fatalf("Ask() error = %v", err)
	}
	deadline, ok := rag.lastContextDeadline()
	if !ok || time.Until(deadline) <= 0 {
		t.Fatalf("trial RAG deadline = %v, ok=%v; want configured request budget without implicit cleanup margin", deadline, ok)
	}
}

func TestTrialServiceDoesNotTurnKnowledgeBaseLookupFailureIntoProblemIDs(t *testing.T) {
	store := &trialStore{err: errors.New("database unavailable")}
	rag := &trialRAG{}
	service, err := NewTrialService(store, rag)
	if err != nil {
		t.Fatalf("NewTrialService() error = %v", err)
	}

	_, err = service.Ask(context.Background(), TrialInput{Query: "问题", KnowledgeBaseIDs: []string{"kb_a"}})
	var lookupErr *TrialLookupError
	if !errors.As(err, &lookupErr) {
		t.Fatalf("Ask() error = %T %v, want TrialLookupError", err, err)
	}
	if lookupErr.Code != "KNOWLEDGE_BASE_LOOKUP_FAILED" || lookupErr.Stage != "preflight" || rag.calls != 0 {
		t.Fatalf("lookup error = %#v, RAG calls = %d, want lookup failure without RAG", lookupErr, rag.calls)
	}
}

func TestTrialServicePreservesRAGProblemKnowledgeBaseIDs(t *testing.T) {
	store := &trialStore{items: map[string]*KnowledgeBase{
		"kb_a": {KnowledgeBaseID: "kb_a", Status: ProductStatusActive, SyncStatus: SyncStatusSucceeded, RAGActiveIndexVersion: 1},
		"kb_b": {KnowledgeBaseID: "kb_b", Status: ProductStatusActive, SyncStatus: SyncStatusSucceeded, RAGActiveIndexVersion: 1},
	}}
	rag := &trialRAG{err: &ragclient.Error{
		StatusCode: 422,
		Code:       "KNOWLEDGE_BASE_INDEXES_UNAVAILABLE",
		Message:    "知识库没有可检索的活动文档",
		Stage:      "retrieval",
		RequestID:  "req_rag",
		Details:    map[string]any{"knowledge_base_ids": []any{"kb_b"}},
	}}
	service, err := NewTrialService(store, rag)
	if err != nil {
		t.Fatalf("NewTrialService() error = %v", err)
	}

	_, err = service.Ask(context.Background(), TrialInput{Query: "问题", KnowledgeBaseIDs: []string{"kb_a", "kb_b"}})
	var dependency *TrialDependencyError
	if !errors.As(err, &dependency) {
		t.Fatalf("Ask() error = %T %v, want TrialDependencyError", err, err)
	}
	if got, want := dependency.ProblemIDs, []string{"kb_b"}; !sameStrings(got, want) {
		t.Fatalf("problem IDs = %#v, want %#v", got, want)
	}
}

type trialStore struct {
	items map[string]*KnowledgeBase
	err   error
}

func (s *trialStore) Find(_ context.Context, id string) (*KnowledgeBase, error) {
	if s.err != nil {
		return nil, s.err
	}
	value, ok := s.items[id]
	if !ok {
		return nil, nil
	}
	copy := *value
	return &copy, nil
}

type trialRAG struct {
	calls       int
	lastRequest ragclient.ChatRequest
	lastContext context.Context
	result      ragclient.ChatResponse
	err         error
}

func (r *trialRAG) Chat(ctx context.Context, request ragclient.ChatRequest) (ragclient.ChatResponse, error) {
	r.calls++
	r.lastContext = ctx
	r.lastRequest = request
	return r.result, r.err
}

func (r *trialRAG) lastContextDeadline() (time.Time, bool) {
	if r.lastContext == nil {
		return time.Time{}, false
	}
	return r.lastContext.Deadline()
}

func sameStrings(left, right []string) bool {
	if len(left) != len(right) {
		return false
	}
	for index := range left {
		if left[index] != right[index] {
			return false
		}
	}
	return true
}
