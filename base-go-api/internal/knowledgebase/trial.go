package knowledgebase

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

// TrialInput is the stateless, non-streaming knowledge-base trial command.
// It intentionally has no application, conversation, or message identity.
type TrialInput struct {
	Query            string
	KnowledgeBaseIDs []string
	MetadataFilter   map[string]any
	// Debug is retained on the internal input for compatibility with callers,
	// but the product trial command is deliberately always non-debug.
	Debug bool
}

type TrialCitation struct {
	CitationID string  `json:"citationId"`
	DocumentID string  `json:"documentId"`
	ChunkID    string  `json:"chunkId"`
	Page       *int    `json:"page"`
	Title      *string `json:"title"`
}

type TrialResult struct {
	RequestID          string             `json:"requestId"`
	Status             string             `json:"status" enums:"answered,insufficient"`
	Answer             string             `json:"answer"`
	Citations          []TrialCitation    `json:"citations"`
	Degraded           bool               `json:"degraded"`
	Usage              map[string]any     `json:"usage"`
	TimingMS           map[string]float64 `json:"timingMs"`
	FinishReason       string             `json:"finishReason"`
	InvalidCitationIDs []string           `json:"invalidCitationIds"`
}

// TrialStore is deliberately narrower than the knowledge-base write store:
// trial authorization reads product state and never mutates it.
type TrialStore interface {
	Find(context.Context, string) (*KnowledgeBase, error)
}

type TrialRAGClient interface {
	Chat(context.Context, ragclient.ChatRequest) (ragclient.ChatResponse, error)
}

type TrialService struct {
	store         TrialStore
	rag           TrialRAGClient
	requestBudget time.Duration
	cleanupMargin time.Duration
}

type TrialServiceConfig struct {
	RequestBudget time.Duration
	CleanupMargin time.Duration
}

const defaultTrialRequestBudget = 10 * time.Second
const defaultTrialCleanupMargin = time.Second

func NewTrialService(store TrialStore, rag TrialRAGClient, configs ...TrialServiceConfig) (*TrialService, error) {
	if store == nil {
		return nil, errors.New("knowledge base trial store is required")
	}
	if rag == nil {
		return nil, errors.New("knowledge base trial RAG client is required")
	}
	requestBudget := defaultTrialRequestBudget
	cleanupMargin := defaultTrialCleanupMargin
	if len(configs) > 0 {
		if configs[0].RequestBudget <= 0 {
			return nil, errors.New("knowledge base trial request budget must be greater than zero")
		}
		if configs[0].CleanupMargin < 0 {
			return nil, errors.New("knowledge base trial cleanup margin must not be negative")
		}
		requestBudget = configs[0].RequestBudget
		cleanupMargin = configs[0].CleanupMargin
	}
	if cleanupMargin >= requestBudget {
		return nil, errors.New("knowledge base trial cleanup margin must be less than request budget")
	}
	return &TrialService{
		store:         store,
		rag:           rag,
		requestBudget: requestBudget,
		cleanupMargin: cleanupMargin,
	}, nil
}

type TrialRejectedError struct {
	HTTPStatus int
	Code       string
	Message    string
	Stage      string
	Retryable  bool
	RequestID  string
	ProblemIDs []string
}

func (e *TrialRejectedError) Error() string {
	if e == nil {
		return "知识库试问被拒绝"
	}
	if e.Message == "" {
		return e.Code
	}
	return e.Message
}

type TrialDependencyError struct {
	HTTPStatus int
	Code       string
	Message    string
	Stage      string
	Retryable  bool
	RequestID  string
	ProblemIDs []string
	Cause      error
}

func (e *TrialDependencyError) Error() string {
	if e == nil {
		return "知识库试问依赖失败"
	}
	if e.Code == "" {
		return e.Message
	}
	return e.Code + ": " + e.Message
}

func (e *TrialDependencyError) Unwrap() error { return e.Cause }

type TrialLookupError struct {
	HTTPStatus int
	Code       string
	Message    string
	Stage      string
	Retryable  bool
	RequestID  string
	Cause      error
}

func (e *TrialLookupError) Error() string {
	if e == nil {
		return "知识库状态读取失败"
	}
	if e.Code == "" {
		return e.Message
	}
	return e.Code + ": " + e.Message
}

func (e *TrialLookupError) Unwrap() error { return e.Cause }

func (s *TrialService) Ask(ctx context.Context, input TrialInput) (TrialResult, error) {
	if ctx == nil {
		ctx = context.Background()
	}
	input, err := normalizeTrialInput(input)
	if err != nil {
		return TrialResult{}, err
	}
	trialContext, cancel := context.WithTimeout(ctx, s.requestBudget)
	defer cancel()
	if timeoutErr := trialContext.Err(); timeoutErr != nil {
		return TrialResult{}, newTrialTimeoutError(trialContext, "request")
	}
	if preflightErr := s.preflight(trialContext, input.KnowledgeBaseIDs); preflightErr != nil {
		if rejected, ok := preflightErr.(*TrialRejectedError); ok {
			rejected.RequestID = platformhttp.RequestIDFromContext(trialContext)
		}
		return TrialResult{}, preflightErr
	}
	outboundContext, outboundCancel := s.outboundContext(trialContext)
	defer outboundCancel()
	if timeoutErr := outboundContext.Err(); timeoutErr != nil {
		return TrialResult{}, newTrialTimeoutError(trialContext, "cleanup")
	}
	response, err := s.rag.Chat(outboundContext, ragclient.ChatRequest{
		Query:            input.Query,
		KnowledgeBaseIDs: append([]string(nil), input.KnowledgeBaseIDs...),
		MetadataFilter:   input.MetadataFilter,
		Debug:            false,
	})
	if err != nil {
		if errors.Is(outboundContext.Err(), context.DeadlineExceeded) {
			return TrialResult{}, newTrialTimeoutError(trialContext, "rag")
		}
		return TrialResult{}, wrapTrialDependencyError(outboundContext, err)
	}
	if response.RequestID == "" {
		response.RequestID = platformhttp.RequestIDFromContext(trialContext)
	}
	return trialResultFromRAG(response), nil
}

func (s *TrialService) outboundContext(parent context.Context) (context.Context, context.CancelFunc) {
	deadline, ok := parent.Deadline()
	if !ok || s.cleanupMargin <= 0 {
		return parent, func() {}
	}
	return context.WithDeadline(parent, deadline.Add(-s.cleanupMargin))
}

func normalizeTrialInput(input TrialInput) (TrialInput, error) {
	input.Query = strings.TrimSpace(input.Query)
	if input.Query == "" || len([]rune(input.Query)) > 4_000 {
		return TrialInput{}, &TrialRejectedError{
			HTTPStatus: 400,
			Code:       "VALIDATION_ERROR",
			Message:    "问题不能为空且长度不能超过 4000",
			Stage:      "request",
		}
	}
	if len(input.KnowledgeBaseIDs) < 1 || len(input.KnowledgeBaseIDs) > 10 {
		return TrialInput{}, &TrialRejectedError{
			HTTPStatus: 400,
			Code:       "VALIDATION_ERROR",
			Message:    "knowledgeBaseIds 必须包含 1 到 10 个知识库",
			Stage:      "request",
		}
	}
	seen := make(map[string]struct{}, len(input.KnowledgeBaseIDs))
	for index, id := range input.KnowledgeBaseIDs {
		id = strings.TrimSpace(id)
		if !strings.HasPrefix(id, "kb_") || len(id) <= len("kb_") || len(id) > 64 {
			return TrialInput{}, &TrialRejectedError{
				HTTPStatus: 400,
				Code:       "VALIDATION_ERROR",
				Message:    fmt.Sprintf("knowledgeBaseIds[%d] 不是合法的 kb_ ID", index),
				Stage:      "request",
			}
		}
		if _, exists := seen[id]; exists {
			return TrialInput{}, &TrialRejectedError{
				HTTPStatus: 400,
				Code:       "VALIDATION_ERROR",
				Message:    "knowledgeBaseIds 不得重复",
				Stage:      "request",
			}
		}
		seen[id] = struct{}{}
		input.KnowledgeBaseIDs[index] = id
	}
	if input.MetadataFilter == nil {
		input.MetadataFilter = map[string]any{}
	}
	return input, nil
}

func (s *TrialService) preflight(ctx context.Context, ids []string) error {
	problems := make([]string, 0)
	for _, id := range ids {
		value, err := s.store.Find(ctx, id)
		if err != nil {
			if errors.Is(ctx.Err(), context.DeadlineExceeded) {
				return newTrialTimeoutError(ctx, "preflight")
			}
			return &TrialLookupError{
				HTTPStatus: 500,
				Code:       "KNOWLEDGE_BASE_LOOKUP_FAILED",
				Message:    "知识库状态读取失败",
				Stage:      "preflight",
				Retryable:  true,
				RequestID:  platformhttp.RequestIDFromContext(ctx),
				Cause:      err,
			}
		}
		if value == nil || value.KnowledgeBaseID != id || value.Status != ProductStatusActive ||
			value.SyncStatus != SyncStatusSucceeded || value.RAGActiveIndexVersion <= 0 {
			problems = append(problems, id)
		}
	}
	if len(problems) == 0 {
		return nil
	}
	return &TrialRejectedError{
		HTTPStatus: 422,
		Code:       "KNOWLEDGE_BASE_NOT_READY",
		Message:    "所选知识库必须存在、处于 active 且有 succeeded 活动索引",
		Stage:      "preflight",
		ProblemIDs: problems,
	}
}

func wrapTrialDependencyError(ctx context.Context, err error) error {
	requestID := platformhttp.RequestIDFromContext(ctx)
	var ragErr *ragclient.Error
	if errors.As(err, &ragErr) {
		if ragErr.RequestID != "" {
			requestID = ragErr.RequestID
		}
		statusCode := httpStatusForRAGError(ragErr)
		return &TrialDependencyError{
			HTTPStatus: statusCode,
			Code:       ragErr.Code,
			Message:    ragErr.Message,
			Stage:      ragErr.Stage,
			Retryable:  ragErr.Retryable,
			RequestID:  requestID,
			ProblemIDs: stringSliceDetail(ragErr.Details, "knowledge_base_ids"),
			Cause:      err,
		}
	}
	return &TrialDependencyError{
		HTTPStatus: 502,
		Code:       "RAG_DEPENDENCY_ERROR",
		Message:    "RAG 服务不可用",
		Stage:      "dependency",
		Retryable:  true,
		RequestID:  requestID,
		Cause:      err,
	}
}

func newTrialTimeoutError(ctx context.Context, stage string) error {
	return &TrialDependencyError{
		HTTPStatus: httpStatusGatewayTimeout,
		Code:       "TRIAL_REQUEST_TIMEOUT",
		Message:    "知识库试问超时",
		Stage:      stage,
		Retryable:  true,
		RequestID:  platformhttp.RequestIDFromContext(ctx),
	}
}

func stringSliceDetail(details map[string]any, key string) []string {
	if values, ok := details[key].([]string); ok {
		return append([]string(nil), values...)
	}
	values, ok := details[key].([]any)
	if !ok {
		return nil
	}
	result := make([]string, 0, len(values))
	for _, value := range values {
		text, ok := value.(string)
		if !ok || text == "" {
			return nil
		}
		result = append(result, text)
	}
	return result
}

const httpStatusGatewayTimeout = 504

func httpStatusForRAGError(err *ragclient.Error) int {
	if err == nil {
		return 502
	}
	if err.StatusCode == 400 || err.StatusCode == 401 || err.StatusCode == 403 || err.StatusCode == 404 || err.StatusCode == 409 || err.StatusCode == 422 {
		return err.StatusCode
	}
	if err.Code == "RAG_TIMEOUT" || err.Code == "RAG_DEPENDENCY_TIMEOUT" ||
		err.Code == "TRIAL_REQUEST_TIMEOUT" || err.Code == "RAG_STAGE_TIMEOUT" {
		return 504
	}
	return 502
}

func trialResultFromRAG(value ragclient.ChatResponse) TrialResult {
	citations := make([]TrialCitation, len(value.Citations))
	for index, citation := range value.Citations {
		citations[index] = TrialCitation{
			CitationID: citation.CitationID,
			DocumentID: citation.DocumentID,
			ChunkID:    citation.ChunkID,
			Page:       citation.Page,
			Title:      citation.Title,
		}
	}
	return TrialResult{
		RequestID:          value.RequestID,
		Status:             value.Status,
		Answer:             value.Answer,
		Citations:          citations,
		Degraded:           value.RerankerDegraded,
		Usage:              value.Usage,
		TimingMS:           value.TimingsMS,
		FinishReason:       value.FinishReason,
		InvalidCitationIDs: value.InvalidCitationIDs,
	}
}
