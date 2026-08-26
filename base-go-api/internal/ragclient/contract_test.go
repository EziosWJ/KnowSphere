package ragclient

import (
	"encoding/json"
	"reflect"
	"sort"
	"testing"
)

func TestTransportTypesMatchCommittedRAGBoundary(t *testing.T) {
	contract := readRAGOpenAPI(t)
	assertTransportFields(t, contract, "RagProfileReferenceResponse", reflect.TypeOf(ProfileReference{}))
	assertTransportFields(t, contract, "KnowledgeBaseResponse", reflect.TypeOf(Projection{}))
	assertTransportFields(t, contract, "DocumentResponse", reflect.TypeOf(DocumentStatus{}))
	assertTransportFields(t, contract, "DocumentResponse", reflect.TypeOf(DocumentProjection{}))
	assertTransportFields(t, contract, "IndexVersionResponse", reflect.TypeOf(IndexVersionStatus{}))
	assertTransportFields(t, contract, "IndexVersionResponse", reflect.TypeOf(IndexVersion{}))
	assertTransportFields(t, contract, "IndexJobResponse", reflect.TypeOf(IndexJobStatus{}))
	assertTransportFields(t, contract, "IndexJobResponse", reflect.TypeOf(IndexJob{}))
	assertTransportFields(t, contract, "ExecutionErrorResponse", reflect.TypeOf(StatusError{}))
	assertTransportFields(t, contract, "ChatRequest", reflect.TypeOf(ChatRequest{}))
	assertTransportFields(t, contract, "ChatResponse", reflect.TypeOf(ChatResponse{}))
	assertTransportFields(t, contract, "CitationResponse", reflect.TypeOf(Citation{}))

	for _, schemaName := range []string{"DocumentResponse", "IndexVersionResponse", "IndexJobResponse"} {
		assertSchemaEnum(t, contract, schemaName, "status", executionStatusValues)
	}

	assertSchemaFields(t, contract, "ApiErrorEnvelope", []string{"request_id", "error"})
	assertSchemaFields(t, contract, "ApiErrorBody", []string{"code", "message", "stage", "retryable", "details"})
	assertSchemaFields(t, contract, "ExecutionErrorResponse", []string{"code", "stage", "message"})
}

func assertTransportFields(t *testing.T, contract openAPIContract, schemaName string, typ reflect.Type) {
	t.Helper()
	schema, ok := contract.Components.Schemas[schemaName]
	if !ok {
		t.Fatalf("RAG OpenAPI is missing schema %q", schemaName)
	}
	var properties map[string]json.RawMessage
	if err := json.Unmarshal(schema.Properties, &properties); err != nil {
		t.Fatalf("decode %s properties: %v", schemaName, err)
	}

	got := jsonFieldNames(typ)
	want := make([]string, 0, len(properties))
	for name := range properties {
		want = append(want, name)
	}
	sort.Strings(want)
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%s properties = %v, Go transport %s = %v", schemaName, want, typ.Name(), got)
	}
	for _, required := range schema.Required {
		if !containsString(got, required) {
			t.Fatalf("%s required field %q is missing from Go transport %s", schemaName, required, typ.Name())
		}
	}
}

func assertSchemaFields(t *testing.T, contract openAPIContract, schemaName string, want []string) {
	t.Helper()
	schema, ok := contract.Components.Schemas[schemaName]
	if !ok {
		t.Fatalf("RAG OpenAPI is missing schema %q", schemaName)
	}
	var properties map[string]json.RawMessage
	if err := json.Unmarshal(schema.Properties, &properties); err != nil {
		t.Fatalf("decode %s properties: %v", schemaName, err)
	}
	got := make([]string, 0, len(properties))
	for name := range properties {
		got = append(got, name)
	}
	sort.Strings(got)
	want = append([]string(nil), want...)
	sort.Strings(want)
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%s properties = %v, want %v", schemaName, got, want)
	}
}

func assertSchemaEnum(t *testing.T, contract openAPIContract, schemaName, propertyName string, want []string) {
	t.Helper()
	schema, ok := contract.Components.Schemas[schemaName]
	if !ok {
		t.Fatalf("RAG OpenAPI is missing schema %q", schemaName)
	}
	var properties map[string]struct {
		Enum []string `json:"enum"`
	}
	if err := json.Unmarshal(schema.Properties, &properties); err != nil {
		t.Fatalf("decode %s properties: %v", schemaName, err)
	}
	got := append([]string(nil), properties[propertyName].Enum...)
	want = append([]string(nil), want...)
	sort.Strings(got)
	sort.Strings(want)
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%s.%s enum = %v, want %v", schemaName, propertyName, got, want)
	}
}

func containsString(values []string, wanted string) bool {
	for _, value := range values {
		if value == wanted {
			return true
		}
	}
	return false
}
