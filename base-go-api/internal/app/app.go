// Package app wires infrastructure dependencies into the HTTP application.
package app

import (
	"fmt"
	"log/slog"
	"os"

	"github.com/gin-gonic/gin"

	"github.com/EziosWJ/base-project-golang/base-go-api/internal/auth"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/capability"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/config"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/dept"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/dictionary"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgedocument"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/logmgmt"
	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/rbac"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/sysconfig"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/usermgmt"
)

// Dependencies holds the named business services the HTTP application assembles.
// All fields are required; a missing service fails application construction.
type Dependencies struct {
	Auth               *auth.Service
	RBAC               *rbac.Service
	Department         *dept.Service
	User               *usermgmt.Service
	Dictionary         *dictionary.Service
	SysConfig          *sysconfig.Service
	File               *filemgmt.Service
	Log                *logmgmt.Service
	KnowledgeBase      *knowledgebase.Service
	KnowledgeBaseTrial *knowledgebase.TrialService
	KnowledgeDocument  *knowledgedocument.Service
	Capability         *capability.Service
}

// Application is the assembled HTTP application and its process logger.
type Application struct {
	Router *gin.Engine
	Logger *slog.Logger
}

// New assembles the HTTP router. Database readiness is supplied by the caller
// so that the application layer does not depend on a concrete database driver.
func New(cfg config.Config, readiness platformhttp.ReadinessChecker, deps Dependencies) (*Application, error) {
	if err := deps.validate(); err != nil {
		return nil, err
	}

	logger, err := newLogger(cfg)
	if err != nil {
		return nil, err
	}

	router := gin.New()
	router.Use(
		platformhttp.RequestMetadata(),
		platformhttp.RequestLogger(logger),
		platformhttp.Recovery(logger),
		platformhttp.CORS(platformhttp.CORSConfig{
			AllowedOrigins: cfg.CORS.AllowedOrigins,
			AllowedMethods: cfg.CORS.AllowedMethods,
			AllowedHeaders: cfg.CORS.AllowedHeaders,
			ExposedHeaders: cfg.CORS.ExposedHeaders,
			MaxAge:         cfg.CORS.MaxAge,
		}),
	)
	router.NoRoute(platformhttp.NotFoundHandler)

	platformhttp.RegisterSystemRoutes(router, platformhttp.SystemRoutes{
		Readiness: readiness,
	})
	authHandler, err := auth.NewHandler(deps.Auth, deps.Auth)
	if err != nil {
		return nil, fmt.Errorf("create authentication handler: %w", err)
	}
	auth.RegisterRoutes(router, authHandler)

	system := router.Group("/api/system")
	system.Use(auth.BearerMiddleware(deps.Auth))

	rbacHandler, err := rbac.NewHandler(deps.RBAC)
	if err != nil {
		return nil, fmt.Errorf("create RBAC handler: %w", err)
	}
	rbac.RegisterRoutes(system, rbacHandler)

	deptHandler, err := dept.NewHandler(deps.Department)
	if err != nil {
		return nil, fmt.Errorf("create department handler: %w", err)
	}
	dept.RegisterRoutes(system, deptHandler)

	userHandler, err := usermgmt.NewHandler(deps.User)
	if err != nil {
		return nil, fmt.Errorf("create user handler: %w", err)
	}
	usermgmt.RegisterRoutes(system, userHandler)

	dictionaryHandler, err := dictionary.NewHandler(deps.Dictionary)
	if err != nil {
		return nil, fmt.Errorf("create dictionary handler: %w", err)
	}
	dictionary.RegisterRoutes(system, dictionaryHandler)

	sysconfig.NewHandler(deps.SysConfig).Register(system)

	fileHandler, err := filemgmt.NewHandler(deps.File)
	if err != nil {
		return nil, fmt.Errorf("create file handler: %w", err)
	}
	filemgmt.RegisterRoutes(system, fileHandler)

	logHandler, err := logmgmt.NewHandler(deps.Log)
	if err != nil {
		return nil, fmt.Errorf("create log handler: %w", err)
	}
	logmgmt.RegisterRoutes(system, logHandler)

	if deps.KnowledgeBase != nil {
		knowledgeBaseHandler, err := knowledgebase.NewHandler(deps.KnowledgeBase)
		if err != nil {
			return nil, fmt.Errorf("create knowledge base handler: %w", err)
		}
		knowledgeBases := router.Group("/api/v1/knowledge-bases")
		knowledgeBases.Use(auth.BearerMiddleware(deps.Auth), auth.RequireAdmin(deps.Auth))
		knowledgebase.RegisterRoutes(knowledgeBases, knowledgeBaseHandler)
		if deps.KnowledgeBaseTrial != nil {
			trialHandler, err := knowledgebase.NewTrialHandler(deps.KnowledgeBaseTrial)
			if err != nil {
				return nil, fmt.Errorf("create knowledge base trial handler: %w", err)
			}
			knowledgebase.RegisterTrialRoutes(knowledgeBases, trialHandler)
		}
	}

	if deps.KnowledgeDocument != nil {
		documents := router.Group("/api/v1/knowledge-bases/:knowledgeBaseID/documents")
		documents.Use(auth.BearerMiddleware(deps.Auth), auth.RequireAdmin(deps.Auth))
		documentHandler, err := knowledgedocument.NewHandler(deps.KnowledgeDocument)
		if err != nil {
			return nil, fmt.Errorf("create knowledge document handler: %w", err)
		}
		knowledgedocument.RegisterRoutes(documents, documentHandler)
	}

	if deps.Capability != nil {
		capabilityHandler, err := capability.NewHandler(deps.Capability)
		if err != nil {
			return nil, fmt.Errorf("create RAG capability handler: %w", err)
		}
		capabilities := router.Group("/api/v1/rag/capabilities")
		capabilities.Use(auth.BearerMiddleware(deps.Auth), auth.RequireAdmin(deps.Auth))
		capability.RegisterRoutes(capabilities, capabilityHandler)
	}

	if cfg.Environment == config.EnvironmentDev && cfg.Swagger.Enabled {
		registerSwaggerUI(router)
	}

	return &Application{Router: router, Logger: logger}, nil
}

func (d Dependencies) validate() error {
	switch {
	case d.Auth == nil:
		return fmt.Errorf("auth service is required")
	case d.RBAC == nil:
		return fmt.Errorf("rbac service is required")
	case d.Department == nil:
		return fmt.Errorf("department service is required")
	case d.User == nil:
		return fmt.Errorf("user service is required")
	case d.Dictionary == nil:
		return fmt.Errorf("dictionary service is required")
	case d.SysConfig == nil:
		return fmt.Errorf("sysconfig service is required")
	case d.File == nil:
		return fmt.Errorf("file service is required")
	case d.Log == nil:
		return fmt.Errorf("log service is required")
	}
	return nil
}

// Build constructs a router for callers that do not need the process logger.
func Build(cfg config.Config, readiness platformhttp.ReadinessChecker, deps Dependencies) (*gin.Engine, error) {
	application, err := New(cfg, readiness, deps)
	if err != nil {
		return nil, err
	}
	return application.Router, nil
}

func newLogger(cfg config.Config) (*slog.Logger, error) {
	level := new(slog.LevelVar)
	if err := level.UnmarshalText([]byte(cfg.Log.Level)); err != nil {
		return nil, fmt.Errorf("parse log level: %w", err)
	}

	options := &slog.HandlerOptions{
		AddSource: cfg.Log.AddSource,
		Level:     level,
	}
	if cfg.Log.Format == "text" {
		return slog.New(slog.NewTextHandler(os.Stdout, options)), nil
	}
	return slog.New(slog.NewJSONHandler(os.Stdout, options)), nil
}
