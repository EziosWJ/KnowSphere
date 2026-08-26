package capability

import (
	"context"
	"errors"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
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

	management, err := adaptStatus(provider.Capabilities.KnowledgeManagement)
	if err != nil {
		return Report{}, err
	}
	indexing, err := adaptStatus(provider.Capabilities.Indexing)
	if err != nil {
		return Report{}, err
	}
	questionAnswering, err := adaptStatus(provider.Capabilities.QuestionAnswering)
	if err != nil {
		return Report{}, err
	}
	worker, err := adaptStatus(provider.Capabilities.Worker)
	if err != nil {
		return Report{}, err
	}
	reranker, err := adaptStatus(provider.Capabilities.Reranker)
	if err != nil {
		return Report{}, err
	}

	return Report{Capabilities: CapabilitySet{
		KnowledgeManagement: management,
		Indexing:            indexing,
		QuestionAnswering:   questionAnswering,
		Worker:              worker,
		Reranker:            reranker,
	}}, nil
}

// adaptStatus is the explicit RAG-to-product adapter. It deliberately copies
// only the product-safe fields and rejects unknown state/reason values before
// they reach the Browser-facing response.
func adaptStatus(value ragclient.CapabilityStatus) (Status, error) {
	if !validStatus(value.Status) {
		return Status{}, ErrInvalidReport
	}
	if _, ok := allowedReasons[value.Reason]; !ok {
		return Status{}, ErrInvalidReport
	}
	optional := value.Optional != nil && *value.Optional
	return Status{
		Status:   value.Status,
		Reason:   value.Reason,
		Optional: optional,
		Missing:  safeMissing(value.Missing),
	}, nil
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
