// Package ragclient contains the small internal HTTP boundary to the RAG
// execution service. It owns transport details, not product authorization or
// knowledge-base lifecycle rules.
package ragclient

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

type ProfileReference struct {
	ProfileID string `json:"profile_id"`
	Version   int    `json:"version"`
}

type Registration struct {
	KnowledgeBaseID   string           `json:"knowledge_base_id,omitempty"`
	Name              string           `json:"name"`
	Description       *string          `json:"description,omitempty"`
	DefaultRAGProfile ProfileReference `json:"default_rag_profile"`
}

// UpdateRequest is the ordinary metadata update contract. The Profile is
// deliberately absent; switching index semantics requires a future explicit
// command and must never be smuggled through PUT metadata editing.
type UpdateRequest struct {
	KnowledgeBaseID string `json:"-"`
	Name            string `json:"name"`
	// The nil value is an explicit clear for ordinary updates, so it must be
	// serialized as JSON null instead of being omitted.
	Description *string `json:"description"`
}

type Projection struct {
	KnowledgeBaseID     string           `json:"knowledge_base_id"`
	Name                string           `json:"name"`
	Description         *string          `json:"description"`
	Status              string           `json:"status"`
	DefaultRAGProfile   ProfileReference `json:"default_rag_profile"`
	CreatedAt           time.Time        `json:"created_at"`
	UpdatedAt           time.Time        `json:"updated_at"`
	ActiveIndexVersion  int              `json:"active_index_version"`
	EmbeddingModelAlias string           `json:"embedding_model_alias"`
	EmbeddingDimension  *int             `json:"embedding_dimension"`
}

type Error struct {
	StatusCode int
	Code       string
	Message    string
	Stage      string
	Retryable  bool
	RequestID  string
	Details    map[string]any
}

func (e *Error) Error() string {
	if e == nil {
		return "RAG 请求失败"
	}
	if e.Code == "" {
		return "RAG 请求失败"
	}
	if e.Message == "" {
		return e.Code
	}
	return e.Code + ": " + e.Message
}

type Client struct {
	baseURL    *url.URL
	apiKey     string
	httpClient *http.Client
}

// These headers carry the absolute upstream deadline and the remaining
// budget observed immediately before the Go client writes the request. The
// absolute value lets RAG account for transport time; the relative value is a
// compatibility aid for proxies that only understand a timeout budget.
const (
	RequestDeadlineHeader = "X-Request-Deadline"
	RequestTimeoutHeader  = "X-Request-Timeout-Ms"
)

func NewClient(baseURL, apiKey string) (*Client, error) {
	return NewClientWithTimeout(baseURL, apiKey, 0)
}

func NewClientWithTimeout(baseURL, apiKey string, timeout time.Duration) (*Client, error) {
	if strings.TrimSpace(baseURL) == "" {
		return nil, errors.New("RAG service base URL is required")
	}
	parsed, err := url.Parse(strings.TrimRight(strings.TrimSpace(baseURL), "/"))
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Host == "" {
		return nil, errors.New("RAG service base URL must be an HTTP URL")
	}
	transport := &http.Client{}
	if timeout > 0 {
		transport.Timeout = timeout
	}
	return &Client{
		baseURL:    parsed,
		apiKey:     apiKey,
		httpClient: transport,
	}, nil
}

func (c *Client) Register(ctx context.Context, registration Registration) (Projection, bool, error) {
	response, statusCode, err := c.do(ctx, http.MethodPost, "/v1/knowledge-bases", registration)
	if err != nil {
		return Projection{}, false, err
	}
	projection, err := decodeProjection(response, statusCode)
	if err != nil {
		return Projection{}, false, err
	}
	return projection, statusCode == http.StatusCreated, nil
}

func (c *Client) Update(ctx context.Context, request UpdateRequest) (Projection, bool, error) {
	if strings.TrimSpace(request.KnowledgeBaseID) == "" || strings.TrimSpace(request.Name) == "" {
		return Projection{}, false, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 知识库更新参数无效", Stage: "request"}
	}
	path := "/v1/knowledge-bases/" + url.PathEscape(request.KnowledgeBaseID)
	request.KnowledgeBaseID = ""
	response, statusCode, err := c.do(ctx, http.MethodPut, path, request)
	if err != nil {
		return Projection{}, false, err
	}
	projection, err := decodeProjection(response, statusCode)
	if err != nil {
		return Projection{}, false, err
	}
	return projection, statusCode == http.StatusCreated, nil
}

// DeleteKnowledgeBase removes an empty RAG knowledge-base execution
// projection. A missing projection is already in the requested final state,
// so 404 is accepted for retry safety.
func (c *Client) DeleteKnowledgeBase(ctx context.Context, knowledgeBaseID string) error {
	path := "/v1/knowledge-bases/" + url.PathEscape(knowledgeBaseID)
	body, statusCode, err := c.do(ctx, http.MethodDelete, path, nil)
	if err != nil {
		return err
	}
	if statusCode == http.StatusNotFound {
		return nil
	}
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return decodeRAGError(body, statusCode)
	}
	return nil
}

func (c *Client) do(ctx context.Context, method, path string, payload any) ([]byte, int, error) {
	return c.doWithHeaders(ctx, method, path, payload, nil)
}

func (c *Client) doWithHeaders(ctx context.Context, method, path string, payload any, extraHeaders map[string]string) ([]byte, int, error) {
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, 0, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 请求参数无效", Stage: "request"}
	}
	endpoint := *c.baseURL
	endpoint.Path = strings.TrimRight(endpoint.Path, "/") + path
	request, err := http.NewRequestWithContext(ctx, method, endpoint.String(), strings.NewReader(string(body)))
	if err != nil {
		return nil, 0, &Error{Code: "RAG_REQUEST_INVALID", Message: "RAG 请求无法创建", Stage: "request"}
	}
	request.Header.Set("Accept", "application/json")
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("X-API-Key", c.apiKey)
	if requestID := platformhttp.RequestIDFromContext(ctx); requestID != "" {
		request.Header.Set(platformhttp.RequestIDHeader, requestID)
	}
	if deadline, ok := ctx.Deadline(); ok {
		request.Header.Set(RequestDeadlineHeader, deadline.UTC().Format(time.RFC3339Nano))
		remaining := time.Until(deadline)
		if remaining < 0 {
			remaining = 0
		}
		request.Header.Set(RequestTimeoutHeader, strconv.FormatInt(int64((remaining+time.Millisecond-1)/time.Millisecond), 10))
	}
	for key, value := range extraHeaders {
		if strings.TrimSpace(value) != "" {
			request.Header.Set(key, value)
		}
	}

	response, err := c.httpClient.Do(request)
	if err != nil {
		requestID := platformhttp.RequestIDFromContext(ctx)
		if isTimeoutError(ctx, err) {
			return nil, 0, &Error{Code: "RAG_DEPENDENCY_TIMEOUT", Message: "RAG 服务请求超时", Stage: "dependency", Retryable: true, RequestID: requestID}
		}
		return nil, 0, &Error{Code: "RAG_DEPENDENCY_UNAVAILABLE", Message: "RAG 服务不可用", Stage: "dependency", Retryable: true, RequestID: requestID}
	}
	defer response.Body.Close()
	responseBody, err := readResponseBody(response)
	if err != nil {
		return nil, response.StatusCode, &Error{Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无法读取", Stage: "dependency"}
	}
	return responseBody, response.StatusCode, nil
}

func isTimeoutError(ctx context.Context, err error) bool {
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return true
	}
	var netErr net.Error
	return errors.As(err, &netErr) && netErr.Timeout()
}

func readResponseBody(response *http.Response) ([]byte, error) {
	const maxResponseBytes = 1 << 20
	return io.ReadAll(io.LimitReader(response.Body, maxResponseBytes))
}

func decodeProjection(body []byte, statusCode int) (Projection, error) {
	if statusCode < http.StatusOK || statusCode >= http.StatusMultipleChoices {
		return Projection{}, decodeRAGError(body, statusCode)
	}
	var projection Projection
	if err := json.Unmarshal(body, &projection); err != nil || projection.KnowledgeBaseID == "" {
		return Projection{}, &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 响应无效", Stage: "dependency"}
	}
	return projection, nil
}

func decodeRAGError(body []byte, statusCode int) error {
	var envelope struct {
		RequestID string `json:"request_id"`
		Error     struct {
			Code      string         `json:"code"`
			Message   string         `json:"message"`
			Stage     string         `json:"stage"`
			Retryable bool           `json:"retryable"`
			Details   map[string]any `json:"details"`
		} `json:"error"`
	}
	if err := json.Unmarshal(body, &envelope); err != nil || envelope.Error.Code == "" {
		return &Error{StatusCode: statusCode, Code: "RAG_DEPENDENCY_ERROR", Message: "RAG 请求失败", Stage: "dependency", RequestID: envelope.RequestID}
	}
	return &Error{
		StatusCode: statusCode,
		Code:       envelope.Error.Code,
		Message:    envelope.Error.Message,
		Stage:      envelope.Error.Stage,
		Retryable:  envelope.Error.Retryable,
		RequestID:  envelope.RequestID,
		Details:    envelope.Error.Details,
	}
}
