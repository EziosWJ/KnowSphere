package app

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"testing"

	"github.com/swaggo/swag"
)

// TestCommittedSwaggerMatchesAnnotations regenerates the Browser-facing
// contract from the Go handlers and compares it with the committed snapshot.
// Keeping this at the generation seam catches stale swagger.json files even
// when the generated docs package itself still compiles.
func TestCommittedSwaggerMatchesAnnotations(t *testing.T) {
	root := baseGoAPIRoot(t)
	parser := swag.New(swag.ParseUsingGoList(true), swag.SetCollectionFormat("csv"))
	parser.PropNamingStrategy = swag.CamelCase
	parser.ParseInternal = true
	if err := parser.ParseAPIMultiSearchDir([]string{root}, "cmd/api/main.go", 100); err != nil {
		t.Fatalf("regenerate Go Swagger: %v", err)
	}

	committed, err := os.ReadFile(filepath.Join(root, "docs", "swagger.json"))
	if err != nil {
		t.Fatalf("read committed Go Swagger: %v", err)
	}
	generated, err := json.Marshal(parser.GetSwagger())
	if err != nil {
		t.Fatalf("encode generated Go Swagger: %v", err)
	}

	var committedDocument, generatedDocument any
	if err := json.Unmarshal(committed, &committedDocument); err != nil {
		t.Fatalf("decode committed Go Swagger: %v", err)
	}
	if err := json.Unmarshal(generated, &generatedDocument); err != nil {
		t.Fatalf("decode generated Go Swagger: %v", err)
	}
	if !jsonEqual(committedDocument, generatedDocument) {
		t.Fatal("committed Go Swagger differs from handler annotations; run swag init -g cmd/api/main.go -o docs --parseInternal")
	}
}

func baseGoAPIRoot(t *testing.T) string {
	t.Helper()
	_, filename, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("resolve Go API root")
	}
	return filepath.Clean(filepath.Join(filepath.Dir(filename), "../.."))
}

func jsonEqual(left, right any) bool {
	leftJSON, leftErr := json.Marshal(left)
	rightJSON, rightErr := json.Marshal(right)
	return leftErr == nil && rightErr == nil && string(leftJSON) == string(rightJSON)
}
