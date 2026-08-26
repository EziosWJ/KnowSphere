package ragclient

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"sort"
	"strings"
	"testing"
)

// TestCapabilityTransportMatchesCommittedRAGContract keeps the Go consumer
// anchored to the RAG service's committed OpenAPI. The test reads the
// properties and required fields from that document instead of repeating a
// second shared schema in Go.
func TestCapabilityTransportMatchesCommittedRAGContract(t *testing.T) {
	contract := readRAGOpenAPI(t)

	assertTransportSchema(t, contract, "CapabilityReportResponse", reflect.TypeOf(CapabilityReport{}))
	assertTransportSchema(t, contract, "CapabilitySetResponse", reflect.TypeOf(CapabilitySet{}))
	assertTransportSchema(t, contract, "CapabilityStatusResponse", reflect.TypeOf(CapabilityStatus{}))

	status := contract.Components.Schemas["CapabilityStatusResponse"]
	var statusProperties map[string]struct {
		Enum []string `json:"enum"`
	}
	if err := json.Unmarshal(status.Properties, &statusProperties); err != nil {
		t.Fatalf("decode CapabilityStatusResponse properties: %v", err)
	}
	gotStates := statusProperties["status"].Enum
	if !reflect.DeepEqual(gotStates, capabilityStatusValues) {
		t.Fatalf("RAG capability status enum = %v, Go consumer = %v", gotStates, capabilityStatusValues)
	}
}

type openAPIContract struct {
	Components struct {
		Schemas map[string]openAPISchema `json:"schemas"`
	} `json:"components"`
}

type openAPISchema struct {
	Properties json.RawMessage `json:"properties"`
	Required   []string        `json:"required"`
}

func readRAGOpenAPI(t *testing.T) openAPIContract {
	t.Helper()
	_, filename, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("resolve capability contract test path")
	}
	path := filepath.Join(filepath.Dir(filename), "../../../knowsphere-rag/docs/openapi.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read committed RAG OpenAPI %s: %v", path, err)
	}
	var contract openAPIContract
	if err := json.Unmarshal(data, &contract); err != nil {
		t.Fatalf("decode committed RAG OpenAPI: %v", err)
	}
	return contract
}

func assertTransportSchema(t *testing.T, contract openAPIContract, schemaName string, typ reflect.Type) {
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

	required := requiredJSONFieldNames(typ)
	wantRequired := append([]string(nil), schema.Required...)
	sort.Strings(wantRequired)
	if !reflect.DeepEqual(required, wantRequired) {
		t.Fatalf("%s required = %v, Go required JSON fields = %v", schemaName, wantRequired, required)
	}
}

func jsonFieldNames(typ reflect.Type) []string {
	fields := make([]string, 0, typ.NumField())
	for index := 0; index < typ.NumField(); index++ {
		name := jsonFieldName(typ.Field(index))
		if name != "" {
			fields = append(fields, name)
		}
	}
	sort.Strings(fields)
	return fields
}

func requiredJSONFieldNames(typ reflect.Type) []string {
	fields := make([]string, 0, typ.NumField())
	for index := 0; index < typ.NumField(); index++ {
		field := typ.Field(index)
		tag := field.Tag.Get("json")
		if tag == "" || strings.Contains(tag, "omitempty") {
			continue
		}
		name := strings.Split(tag, ",")[0]
		if name != "" && name != "-" {
			fields = append(fields, name)
		}
	}
	sort.Strings(fields)
	return fields
}

func jsonFieldName(field reflect.StructField) string {
	tag := field.Tag.Get("json")
	if tag == "" {
		return field.Name
	}
	name := strings.Split(tag, ",")[0]
	if name == "-" {
		return ""
	}
	return name
}
