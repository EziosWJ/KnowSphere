package ragclient

import (
	"context"
	"encoding/json"
	"net/http"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

// ChatRequest is the service-to-service non-streaming trial contract. It does
// not carry browser identity, a session, or a message history.
type ChatRequest struct {
	Query            string         `json:"query"`
	KnowledgeBaseIDs []string       `json:"knowledge_base_ids"`
	MetadataFilter   map[string]any `json:"metadata_filter,omitempty"`
	Debug            bool           `json:"debug,omitempty"`
}

type Citation struct {
	CitationID string  `json:"citation_id"`
	DocumentID string  `json:"document_id"`
	ChunkID    string  `json:"chunk_id"`
	Page       *int    `json:"page"`
	Title      *string `json:"title"`
}

// ChatResponse is the provider response retained by the Go trial envelope.
type ChatResponse struct {
	RequestID          string             `json:"request_id"`
	Status             string             `json:"status"`
	Answer             string             `json:"answer"`
	Citations          []Citation         `json:"citations"`
	RerankerDegraded   bool               `json:"reranker_degraded"`
	Usage              map[string]any     `json:"usage"`
	TimingsMS          map[string]float64 `json:"timings_ms"`
	FinishReason       string             `json:"finish_reason"`
	InvalidCitationIDs []string           `json:"invalid_citation_ids"`
}

// Chat calls RAG exactly once. In particular, this method deliberately has
// no retry loop: non-streaming generation can incur model cost and must not be
// duplicated by a platform transport retry.
func (c *Client) Chat(ctx context.Context, request ChatRequest) (ChatResponse, error) {
	body, statusCode, err := c.do(ctx, http.MethodPost, "/v1/chat", request)
	if err != nil {
		return ChatResponse{}, err
	}
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return ChatResponse{}, decodeRAGError(body, statusCode)
	}
	var result ChatResponse
	if err := json.Unmarshal(body, &result); err != nil || !validChatResponse(result) {
		return ChatResponse{}, &Error{
			StatusCode: statusCode,
			Code:       "RAG_DEPENDENCY_ERROR",
			Message:    "RAG 问答响应无效",
			Stage:      "dependency",
			RequestID:  platformhttp.RequestIDFromContext(ctx),
		}
	}
	if result.RequestID == "" {
		result.RequestID = platformhttp.RequestIDFromContext(ctx)
	}
	return result, nil
}

func validChatResponse(value ChatResponse) bool {
	return value.RequestID != "" && value.Status != "" && value.Answer != "" &&
		value.Citations != nil && value.Usage != nil && value.TimingsMS != nil &&
		value.FinishReason != ""
}
