package capability

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestCommittedSwaggerDescribesConcreteCapabilityData(t *testing.T) {
	_, filename, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("resolve capability Swagger test path")
	}
	path := filepath.Join(filepath.Dir(filename), "../../docs/swagger.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read committed Swagger %s: %v", path, err)
	}

	var document struct {
		Paths map[string]map[string]struct {
			Responses map[string]struct {
				Schema struct {
					Ref string `json:"$ref"`
				} `json:"schema"`
			} `json:"responses"`
		} `json:"paths"`
		Definitions map[string]map[string]json.RawMessage `json:"definitions"`
	}
	if err := json.Unmarshal(data, &document); err != nil {
		t.Fatalf("decode committed Swagger: %v", err)
	}

	operation, ok := document.Paths["/api/v1/rag/capabilities"]["get"]
	if !ok {
		t.Fatal("committed Swagger is missing GET /api/v1/rag/capabilities")
	}
	if got := operation.Responses["200"].Schema.Ref; got != "#/definitions/capability.capabilityEnvelope" {
		t.Fatalf("capability success schema = %q, want concrete envelope", got)
	}
	envelope := document.Definitions["capability.capabilityEnvelope"]
	dataField, ok := envelope["properties"]
	if !ok {
		t.Fatal("capability envelope has no properties")
	}
	var properties map[string]struct {
		Ref string `json:"$ref"`
	}
	if err := json.Unmarshal(dataField, &properties); err != nil {
		t.Fatalf("decode capability envelope properties: %v", err)
	}
	if got := properties["data"].Ref; got != "#/definitions/capability.Report" {
		t.Fatalf("capability envelope data schema = %q, want capability.Report", got)
	}

	assertDefinitionRef(t, document.Definitions, "capability.Report", "capabilities", "#/definitions/capability.CapabilitySet")
	assertDefinitionProperties(t, document.Definitions, "capability.CapabilitySet", []string{
		"indexing",
		"knowledge_management",
		"question_answering",
		"reranker",
		"worker",
	})
}

func assertDefinitionRef(
	t *testing.T,
	definitions map[string]map[string]json.RawMessage,
	definitionName string,
	propertyName string,
	wantRef string,
) {
	t.Helper()
	definition, ok := definitions[definitionName]
	if !ok {
		t.Fatalf("committed Swagger is missing definition %q", definitionName)
	}
	properties, ok := definition["properties"]
	if !ok {
		t.Fatalf("Swagger definition %q has no properties", definitionName)
	}
	var fields map[string]struct {
		Ref string `json:"$ref"`
	}
	if err := json.Unmarshal(properties, &fields); err != nil {
		t.Fatalf("decode %s properties: %v", definitionName, err)
	}
	if got := fields[propertyName].Ref; got != wantRef {
		t.Fatalf("%s.%s schema = %q, want %q", definitionName, propertyName, got, wantRef)
	}
}

func assertDefinitionProperties(
	t *testing.T,
	definitions map[string]map[string]json.RawMessage,
	definitionName string,
	want []string,
) {
	t.Helper()
	definition, ok := definitions[definitionName]
	if !ok {
		t.Fatalf("committed Swagger is missing definition %q", definitionName)
	}
	properties, ok := definition["properties"]
	if !ok {
		t.Fatalf("Swagger definition %q has no properties", definitionName)
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(properties, &fields); err != nil {
		t.Fatalf("decode %s properties: %v", definitionName, err)
	}
	for _, name := range want {
		if _, ok := fields[name]; !ok {
			t.Fatalf("Swagger definition %q is missing property %q", definitionName, name)
		}
	}
	if len(fields) != len(want) {
		t.Fatalf("Swagger definition %q properties = %v, want exactly %v", definitionName, fields, want)
	}
}
