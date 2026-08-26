// Package knowledgebase owns product knowledge-base records and their RAG
// synchronization projection. RAG remains the execution-side owner.
package knowledgebase

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/audit"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
)

const (
	DefaultRAGProfileID      = "profile_01J5P1D5RAGDEFAULT0000000"
	DefaultRAGProfileVersion = 1

	SyncStatusPending    = "pending"
	SyncStatusSucceeded  = "succeeded"
	SyncStatusFailed     = "failed"
	ProductStatusActive  = "active"
	ProductStatusDeleted = "deleted"
)

var (
	ErrNotFound      = errors.New("知识库不存在")
	ErrInvalid       = errors.New("知识库参数错误")
	ErrConflict      = errors.New("知识库已存在或内容冲突")
	ErrRAGDependency = errors.New("RAG 服务不可用")
)

type KnowledgeBase struct {
	KnowledgeBaseID       string    `gorm:"column:knowledge_base_id;primaryKey" json:"knowledgeBaseId"`
	Name                  string    `gorm:"column:name" json:"name"`
	Description           *string   `gorm:"column:description" json:"description"`
	Status                string    `gorm:"column:status" json:"status" enums:"active,deleted"`
	RAGProfileID          string    `gorm:"column:rag_profile_id" json:"ragProfileId"`
	RAGProfileVersion     int       `gorm:"column:rag_profile_version" json:"ragProfileVersion"`
	SyncStatus            string    `gorm:"column:sync_status" json:"syncStatus" enums:"pending,succeeded,failed"`
	SyncErrorStage        string    `gorm:"column:sync_error_stage" json:"syncErrorStage,omitempty"`
	SyncErrorCode         string    `gorm:"column:sync_error_code" json:"syncErrorCode,omitempty"`
	SyncErrorMessage      string    `gorm:"column:sync_error_message" json:"syncErrorMessage,omitempty"`
	RAGActiveIndexVersion int       `gorm:"column:rag_active_index_version" json:"ragActiveIndexVersion,omitempty"`
	EmbeddingModelAlias   string    `gorm:"column:embedding_model_alias" json:"embeddingModelAlias,omitempty"`
	EmbeddingDimension    *int      `gorm:"column:embedding_dimension" json:"embeddingDimension,omitempty"`
	CreatedAt             time.Time `gorm:"column:created_at" json:"createdAt"`
	UpdatedAt             time.Time `gorm:"column:updated_at" json:"updatedAt"`
}

func (KnowledgeBase) TableName() string { return "knowledge_base" }

type CreateInput struct {
	Name        string
	Description *string
}

// UpdateInput is the ordinary metadata edit command. Nil fields mean that the
// caller did not submit that field and the product value must be preserved.
// RAG Profile is intentionally absent: changing index semantics is a separate
// command and is not part of ordinary knowledge-base editing.
type UpdateInput struct {
	Name           *string
	Description    *string
	DescriptionSet bool
}

type PageQuery struct {
	Page     int
	PageSize int
}

type Page struct {
	Records  []KnowledgeBase `json:"records"`
	Total    int64           `json:"total"`
	Page     int             `json:"page"`
	PageSize int             `json:"pageSize"`
}

type SyncFailure struct {
	Stage     string
	Code      string
	Message   string
	RequestID string
}

type AuditEvent = audit.Event
type AuditMetadata = audit.Metadata

type Store interface {
	Create(context.Context, KnowledgeBase) (KnowledgeBase, error)
	Find(context.Context, string) (*KnowledgeBase, error)
	Page(context.Context, PageQuery) (Page, error)
	Update(context.Context, KnowledgeBase) (KnowledgeBase, error)
	MarkPending(context.Context, string) error
	MarkSynced(context.Context, string, ragclient.Projection, AuditEvent) (*KnowledgeBase, error)
	MarkFailed(context.Context, string, SyncFailure) (*KnowledgeBase, error)
}

// DeletionStore is the optional persistence seam for the product lifecycle
// delete state machine. It is kept separate from Store so read/sync fakes do
// not have to implement deletion-only operations.
type DeletionStore interface {
	HasNonDeletedDocuments(context.Context, string) (bool, error)
	MarkDeleted(context.Context, string, AuditEvent) (*KnowledgeBase, error)
}

type RAGClient interface {
	Register(context.Context, ragclient.Registration) (ragclient.Projection, bool, error)
	Update(context.Context, ragclient.UpdateRequest) (ragclient.Projection, bool, error)
}

type DeletionRAGClient interface {
	DeleteKnowledgeBase(context.Context, string) error
}

type SyncOperationError struct {
	HTTPStatus int
	Code       string
	Message    string
	Stage      string
	RequestID  string
	Cause      error
}

func (e *SyncOperationError) Error() string {
	if e == nil {
		return "知识库同步失败"
	}
	if e.Code == "" {
		return e.Message
	}
	return e.Code + ": " + e.Message
}

func (e *SyncOperationError) Unwrap() error { return e.Cause }

func newPrefixedULID(prefix string) (string, error) {
	const alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
	var value [16]byte
	if _, err := rand.Read(value[6:]); err != nil {
		return "", fmt.Errorf("generate resource ID: %w", err)
	}
	timestamp := uint64(time.Now().UnixMilli()) & ((1 << 48) - 1)
	value[0] = byte(timestamp >> 40)
	value[1] = byte(timestamp >> 32)
	value[2] = byte(timestamp >> 24)
	value[3] = byte(timestamp >> 16)
	value[4] = byte(timestamp >> 8)
	value[5] = byte(timestamp)
	return prefix + encodeULID(value, alphabet), nil
}

func encodeULID(value [16]byte, alphabet string) string {
	var encoded [26]byte
	for character := range encoded {
		var index byte
		for bit := 0; bit < 5; bit++ {
			index <<= 1
			streamBit := character*5 + bit
			if streamBit < 2 {
				continue
			}
			valueBit := streamBit - 2
			index |= (value[valueBit/8] >> (7 - valueBit%8)) & 1
		}
		encoded[character] = alphabet[index]
	}
	return string(encoded[:])
}

// NewPrefixedULID exposes the shared resource identity format to modules that
// create product-owned resources while keeping the encoding implementation in
// one place.
func NewPrefixedULID(prefix string) (string, error) { return newPrefixedULID(prefix) }

func normalizeCreateInput(input CreateInput) (CreateInput, error) {
	input.Name = strings.TrimSpace(input.Name)
	if input.Name == "" || len([]rune(input.Name)) > 200 {
		return CreateInput{}, ErrInvalid
	}
	if input.Description != nil {
		description := strings.TrimSpace(*input.Description)
		if description == "" {
			input.Description = nil
		} else {
			input.Description = &description
		}
	}
	return input, nil
}

func normalizeUpdateInput(input UpdateInput) (UpdateInput, error) {
	if input.Name != nil {
		name := strings.TrimSpace(*input.Name)
		if name == "" || len([]rune(name)) > 200 {
			return UpdateInput{}, ErrInvalid
		}
		input.Name = &name
	}
	if input.Description != nil {
		input.DescriptionSet = true
		description := strings.TrimSpace(*input.Description)
		if description == "" {
			input.Description = nil
		} else {
			input.Description = &description
		}
	}
	if input.Name == nil && !input.DescriptionSet {
		return UpdateInput{}, ErrInvalid
	}
	return input, nil
}
