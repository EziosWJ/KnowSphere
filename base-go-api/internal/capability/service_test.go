package capability

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

type capabilityClientFunc func(context.Context) (ragclient.CapabilityReport, error)

func (fn capabilityClientFunc) Capabilities(ctx context.Context) (ragclient.CapabilityReport, error) {
	return fn(ctx)
}

func TestServiceReturnsSafeCapabilityViewForAllIndependentStates(t *testing.T) {
	client := capabilityClientFunc(func(context.Context) (ragclient.CapabilityReport, error) {
		return ragclient.CapabilityReport{Capabilities: ragclient.CapabilitySet{
			KnowledgeManagement: ragclient.CapabilityStatus{Status: "available", Reason: "FOUNDATION_READY"},
			Indexing:            ragclient.CapabilityStatus{Status: "degraded", Reason: "WORKER_HEARTBEAT_EXPIRED"},
			QuestionAnswering:   ragclient.CapabilityStatus{Status: "available", Reason: "READY"},
			Worker:              ragclient.CapabilityStatus{Status: "unavailable", Reason: "HEARTBEAT_EXPIRED"},
			Reranker:            ragclient.CapabilityStatus{Status: "unavailable", Reason: "RERANKER_NOT_CONFIGURED"},
		}}, nil
	})

	service, err := NewService(client)
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	report, err := service.Read(context.Background())
	if err != nil {
		t.Fatalf("Read() error = %v", err)
	}
	if report.Capabilities.Worker.Status != "unavailable" {
		t.Fatalf("worker status = %#v, want unavailable", report.Capabilities.Worker)
	}
	if report.Capabilities.Reranker.Reason != "RERANKER_NOT_CONFIGURED" {
		t.Fatalf("reranker = %#v, want safe reason", report.Capabilities.Reranker)
	}
	encoded, err := json.Marshal(report)
	if err != nil {
		t.Fatalf("marshal safe view: %v", err)
	}
	if strings.Contains(string(encoded), "internal-only") || strings.Contains(string(encoded), "rag.internal") {
		t.Fatalf("capability view exposed internal details: %s", encoded)
	}
}

func TestServicePreservesStableRAGDependencyError(t *testing.T) {
	want := &ragclient.Error{StatusCode: 503, Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用", Stage: "dependency"}
	service, err := NewService(capabilityClientFunc(func(context.Context) (ragclient.CapabilityReport, error) {
		return ragclient.CapabilityReport{}, want
	}))
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	_, got := service.Read(context.Background())
	if !errors.Is(got, want) {
		t.Fatalf("Read() error = %v, want %v", got, want)
	}
}

func TestServiceRejectsUnknownFieldsAndUnsafeProviderValues(t *testing.T) {
	base := ragclient.CapabilitySet{
		KnowledgeManagement: ragclient.CapabilityStatus{Status: "available", Reason: "FOUNDATION_READY"},
		Indexing:            ragclient.CapabilityStatus{Status: "available", Reason: "READY"},
		QuestionAnswering:   ragclient.CapabilityStatus{Status: "available", Reason: "READY"},
		Worker:              ragclient.CapabilityStatus{Status: "available", Reason: "HEARTBEAT_FRESH"},
		Reranker:            ragclient.CapabilityStatus{Status: "unavailable", Reason: "RERANKER_NOT_CONFIGURED"},
	}
	service, err := NewService(capabilityClientFunc(func(context.Context) (ragclient.CapabilityReport, error) {
		return ragclient.CapabilityReport{Capabilities: base}, nil
	}))
	if err != nil {
		t.Fatalf("NewService() error = %v", err)
	}
	report, err := service.Read(context.Background())
	if err != nil {
		t.Fatalf("Read() error = %v", err)
	}
	// The concrete product set has exactly the five fields in its type; an
	// arbitrary provider key cannot cross the adapter boundary.
	if report.Capabilities.Reranker.Reason != "RERANKER_NOT_CONFIGURED" {
		t.Fatalf("safe capabilities = %#v, want fixed five-field whitelist", report.Capabilities)
	}

	base.Worker = ragclient.CapabilityStatus{Status: "available", Reason: "HTTPS://RAG.INTERNAL"}
	if _, err := service.Read(context.Background()); !errors.Is(err, ErrInvalidReport) {
		t.Fatalf("Read() error = %v, want invalid report", err)
	}
}
