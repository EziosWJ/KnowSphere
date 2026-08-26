// Package capability exposes the administrator-only RAG capability status view.
package capability

import (
	"context"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

const (
	KnowledgeManagement = "knowledge_management"
	Indexing            = "indexing"
	QuestionAnswering   = "question_answering"
	Worker              = "worker"
	Reranker            = "reranker"
)

type Status struct {
	Status   string   `json:"status"`
	Reason   string   `json:"reason"`
	Optional bool     `json:"optional,omitempty"`
	Missing  []string `json:"missing,omitempty"`
}

// CapabilitySet is the product-facing, concrete view of the five RAG
// capabilities. It is intentionally separate from ragclient.CapabilitySet so
// the browser contract cannot become an accidental projection of RAG's
// transport model.
type CapabilitySet struct {
	KnowledgeManagement Status `json:"knowledge_management"`
	Indexing            Status `json:"indexing"`
	QuestionAnswering   Status `json:"question_answering"`
	Worker              Status `json:"worker"`
	Reranker            Status `json:"reranker"`
}

type Report struct {
	Capabilities CapabilitySet `json:"capabilities"`
}

type Client interface {
	Capabilities(context.Context) (ragclient.CapabilityReport, error)
}
