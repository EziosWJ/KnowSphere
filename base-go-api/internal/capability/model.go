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

type Report struct {
	Capabilities map[string]Status `json:"capabilities"`
}

type Client interface {
	Capabilities(context.Context) (ragclient.CapabilityReport, error)
}
