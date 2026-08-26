package ragclient

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

var capabilityStatusValues = []string{"available", "unavailable", "degraded"}

// CapabilityStatus is the transport DTO for the RAG capability contract.
// Internal addresses and credentials are never represented in this boundary
// type. Its shape is checked against knowsphere-rag/docs/openapi.json by the
// capability contract test; product code must use the explicit adapter in the
// capability package instead of this type.
type CapabilityStatus struct {
	Status   string   `json:"status"`
	Reason   string   `json:"reason"`
	Optional *bool    `json:"optional,omitempty"`
	Missing  []string `json:"missing,omitempty"`
}

// CapabilitySet is the fixed set reported by the RAG capability endpoint.
// Keeping the fields concrete makes an omitted capability a contract error
// instead of silently turning it into an empty map entry.
type CapabilitySet struct {
	KnowledgeManagement CapabilityStatus `json:"knowledge_management"`
	Indexing            CapabilityStatus `json:"indexing"`
	QuestionAnswering   CapabilityStatus `json:"question_answering"`
	Worker              CapabilityStatus `json:"worker"`
	Reranker            CapabilityStatus `json:"reranker"`
}

type CapabilityReport struct {
	Capabilities CapabilitySet `json:"capabilities"`
}

// Capabilities reads the RAG capability boundary with the service-level key.
// It is a status read and therefore does not retry or expose upstream bodies.
func (c *Client) Capabilities(ctx context.Context) (CapabilityReport, error) {
	body, statusCode, err := c.get(ctx, "/v1/capabilities")
	if err != nil {
		return CapabilityReport{}, err
	}
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return CapabilityReport{}, decodeCapabilityError(body, statusCode)
	}

	var report CapabilityReport
	if err := json.Unmarshal(body, &report); err != nil || !hasRequiredCapabilities(report) {
		return CapabilityReport{}, &Error{
			StatusCode: statusCode,
			Code:       "RAG_DEPENDENCY_ERROR",
			Message:    "RAG 能力响应无效",
			Stage:      "dependency",
		}
	}
	return report, nil
}

func (c *Client) get(ctx context.Context, path string) ([]byte, int, error) {
	endpoint := *c.baseURL
	endpoint.Path = strings.TrimRight(endpoint.Path, "/") + path
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint.String(), http.NoBody)
	if err != nil {
		return nil, 0, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 请求无法创建", Stage: "request"}
	}
	request.Header.Set("Accept", "application/json")
	request.Header.Set("X-API-Key", c.apiKey)
	if requestID := platformhttp.RequestIDFromContext(ctx); requestID != "" {
		request.Header.Set(platformhttp.RequestIDHeader, requestID)
	}

	response, err := c.httpClient.Do(request)
	if err != nil {
		return nil, 0, &Error{Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用", Stage: "dependency"}
	}
	defer response.Body.Close()
	responseBody, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
	if err != nil {
		return nil, response.StatusCode, &Error{Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无法读取", Stage: "dependency"}
	}
	return responseBody, response.StatusCode, nil
}

func decodeCapabilityError(body []byte, statusCode int) error {
	var envelope struct {
		Error struct {
			Code    string `json:"code"`
			Message string `json:"message"`
			Stage   string `json:"stage"`
		} `json:"error"`
	}
	if err := json.Unmarshal(body, &envelope); err != nil || envelope.Error.Code == "" {
		return &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 请求失败", Stage: "dependency"}
	}
	return &Error{
		StatusCode: statusCode,
		Code:       envelope.Error.Code,
		Message:    "RAG 能力状态暂不可用",
		Stage:      envelope.Error.Stage,
	}
}

func hasRequiredCapabilities(report CapabilityReport) bool {
	return report.Capabilities.KnowledgeManagement.Status != "" &&
		report.Capabilities.Indexing.Status != "" &&
		report.Capabilities.QuestionAnswering.Status != "" &&
		report.Capabilities.Worker.Status != "" &&
		report.Capabilities.Reranker.Status != ""
}
