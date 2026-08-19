package capability

import (
	"context"
	"errors"
)

var ErrInvalidReport = errors.New("RAG 能力响应无效")

var allowedReasons = map[string]struct{}{
	"FOUNDATION_READY": {}, "FOUNDATION_NOT_READY": {},
	"EMBEDDING_NOT_AVAILABLE": {}, "WORKER_NOT_AVAILABLE": {},
	"CHAT_NOT_AVAILABLE": {}, "RERANKER_DEGRADED": {}, "READY": {},
	"WORKER_HEARTBEAT_UNAVAILABLE": {}, "WORKER_HEARTBEAT_EXPIRED": {},
	"HEARTBEAT_FRESH": {}, "HEARTBEAT_MISSING": {}, "HEARTBEAT_EXPIRED": {},
	"EMBEDDING_NOT_CONFIGURED": {}, "CHAT_NOT_CONFIGURED": {},
	"RERANKER_NOT_CONFIGURED": {}, "MODEL_HEALTHCHECK_FAILED": {},
}

type Service struct {
	client Client
}

func NewService(client Client) (*Service, error) {
	if client == nil {
		return nil, errors.New("RAG capability client is required")
	}
	return &Service{client: client}, nil
}

// Read obtains the provider report and copies only the safe capability fields
// into the platform domain view. Unknown provider fields are intentionally
// discarded so addresses and credentials can never cross this boundary.
func (s *Service) Read(ctx context.Context) (Report, error) {
	provider, err := s.client.Capabilities(ctx)
	if err != nil {
		return Report{}, err
	}
	result := Report{Capabilities: make(map[string]Status, 5)}
	for _, name := range []string{KnowledgeManagement, Indexing, QuestionAnswering, Worker, Reranker} {
		value, ok := provider.Capabilities[name]
		if !ok || !validStatus(value.Status) {
			return Report{}, ErrInvalidReport
		}
		if _, ok := allowedReasons[value.Reason]; !ok {
			return Report{}, ErrInvalidReport
		}
		result.Capabilities[name] = Status{
			Status:   value.Status,
			Reason:   value.Reason,
			Optional: value.Optional,
			Missing:  safeMissing(value.Missing),
		}
	}
	return result, nil
}

func validStatus(value string) bool {
	return value == "available" || value == "unavailable" || value == "degraded"
}

func safeMissing(values []string) []string {
	result := make([]string, 0, len(values))
	for _, value := range values {
		switch value {
		case "base_url", "model", "api_key", "health_url":
			result = append(result, value)
		}
	}
	return result
}
