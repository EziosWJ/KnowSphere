package config

import (
	"strings"
	"testing"
	"time"
)

func TestValidateRequiresHTTPWriteTimeoutAboveRAGBudget(t *testing.T) {
	cfg := Config{
		Environment: EnvironmentTest,
		Service:     ServiceConfig{Name: "knowsphere-api"},
		HTTP: HTTPConfig{
			Address:         ":8080",
			ReadTimeout:     time.Second,
			WriteTimeout:    10 * time.Second,
			IdleTimeout:     time.Second,
			ShutdownTimeout: time.Second,
		},
		CORS: CORSConfig{
			AllowedOrigins: []string{"*"}, AllowedMethods: []string{"GET"}, AllowedHeaders: []string{"Authorization"},
		},
		Database: DatabaseConfig{
			Driver: "postgres", URL: "postgres://db", Username: "user", Password: "password", MaxOpenConns: 1,
		},
		File: FileConfig{StorageRoot: "/tmp/uploads"},
		JWT:  JWTConfig{Secret: "secret", Issuer: "issuer", Audience: "audience", TTL: time.Hour},
		RAG: RAGConfig{BaseURL: "http://rag", Timeout: 10 * time.Second, Reconciliation: RAGReconciliationConfig{
			Interval: time.Second, BatchSize: 1, Timeout: time.Second, Concurrency: 1,
		}},
		Log: LogConfig{Level: "info", Format: "json"},
	}
	if err := cfg.Validate(); err == nil || !strings.Contains(err.Error(), "http.write_timeout must be greater than rag.timeout") {
		t.Fatalf("Validate() error = %v, want write timeout budget error", err)
	}
}
