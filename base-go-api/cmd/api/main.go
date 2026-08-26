// Command api starts the Go REST API.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	_ "github.com/EziosWJ/base-project-golang/base-go-api/docs"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/app"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/auth"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/capability"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/config"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/dept"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/dictionary"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/filemgmt"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgebase"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/knowledgedocument"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/logmgmt"
	platformdatabase "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/database"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/ragclient"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/rbac"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/sysconfig"
	"github.com/EziosWJ/base-project-golang/base-go-api/internal/usermgmt"
)

const defaultUserPassword = "admin123"

// @title KnowSphere Platform API
// @version 0.1.0
// @description 知域 KnowSphere 平台后台 API，提供认证、RBAC、部门、用户、字典、系统配置、文件与日志等平台能力。
// @BasePath /
// @securityDefinitions.apikey BearerAuth
// @in header
// @name Authorization
func main() {
	cfg, err := config.Load()
	if err != nil {
		slog.Error("load configuration", "error", err)
		os.Exit(1)
	}

	database, err := platformdatabase.Open(context.Background(), cfg.Database)
	if err != nil {
		slog.Error("open database", "error", err)
		os.Exit(1)
	}
	defer func() {
		if err := database.Close(); err != nil {
			applicationLogger := slog.Default()
			applicationLogger.Error("close database", "error", err)
		}
	}()

	authService, err := newAuthService(database, cfg.JWT)
	if err != nil {
		slog.Error("build authentication service", "error", err)
		os.Exit(1)
	}

	rbacService, err := rbac.NewService(rbac.NewRepository(database.GORM))
	if err != nil {
		slog.Error("build RBAC service", "error", err)
		os.Exit(1)
	}
	deptService, err := dept.NewService(dept.NewRepository(database.GORM))
	if err != nil {
		slog.Error("build department service", "error", err)
		os.Exit(1)
	}
	userService, err := usermgmt.NewService(usermgmt.NewRepository(database.GORM), defaultUserPassword)
	if err != nil {
		slog.Error("build user service", "error", err)
		os.Exit(1)
	}
	dictionaryService, err := dictionary.NewService(dictionary.NewRepository(database.GORM))
	if err != nil {
		slog.Error("build dictionary service", "error", err)
		os.Exit(1)
	}
	configService := sysconfig.NewService(sysconfig.NewRepository(database.GORM))
	fileStorage, err := filemgmt.NewLocalStorage(cfg.File.StorageRoot)
	if err != nil {
		slog.Error("build file storage", "error", err)
		os.Exit(1)
	}
	fileService, err := filemgmt.NewService(filemgmt.NewRepository(database.GORM), fileStorage)
	if err != nil {
		slog.Error("build file service", "error", err)
		os.Exit(1)
	}
	logService, err := logmgmt.NewService(logmgmt.NewRepository(database.GORM), configService)
	if err != nil {
		slog.Error("build log service", "error", err)
		os.Exit(1)
	}
	ragClient, err := ragclient.NewClientWithTimeout(cfg.RAG.BaseURL, cfg.RAG.APIKey, cfg.RAG.Timeout)
	if err != nil {
		slog.Error("build RAG client", "error", err)
		os.Exit(1)
	}
	knowledgeBaseService, err := knowledgebase.NewService(
		knowledgebase.NewRepository(database.GORM), ragClient,
	)
	if err != nil {
		slog.Error("build knowledge base service", "error", err)
		os.Exit(1)
	}
	knowledgeBaseTrialService, err := knowledgebase.NewTrialService(
		knowledgebase.NewRepository(database.GORM), ragClient,
		knowledgebase.TrialServiceConfig{
			RequestBudget: cfg.RAG.RequestBudget,
			CleanupMargin: cfg.RAG.CleanupMargin,
		},
	)
	if err != nil {
		slog.Error("build knowledge base trial service", "error", err)
		os.Exit(1)
	}
	knowledgeDocumentRepository := knowledgedocument.NewRepository(database.GORM)
	knowledgeDocumentService, err := knowledgedocument.NewService(
		knowledgeDocumentRepository, fileService, ragClient,
	)
	if err != nil {
		slog.Error("build knowledge document service", "error", err)
		os.Exit(1)
	}
	capabilityService, err := capability.NewService(ragClient)
	if err != nil {
		slog.Error("build RAG capability service", "error", err)
		os.Exit(1)
	}

	application, err := app.New(*cfg, database, app.Dependencies{
		Auth:               authService,
		RBAC:               rbacService,
		Department:         deptService,
		User:               userService,
		Dictionary:         dictionaryService,
		SysConfig:          configService,
		File:               fileService,
		Log:                logService,
		KnowledgeBase:      knowledgeBaseService,
		KnowledgeBaseTrial: knowledgeBaseTrialService,
		KnowledgeDocument:  knowledgeDocumentService,
		Capability:         capabilityService,
	})
	if err != nil {
		slog.Error("build application", "error", err)
		os.Exit(1)
	}
	reconciler, err := knowledgedocument.NewReconciler(
		knowledgeDocumentService,
		knowledgeDocumentRepository,
		knowledgedocument.ReconcilerConfig{
			Interval:    cfg.RAG.Reconciliation.Interval,
			BatchSize:   cfg.RAG.Reconciliation.BatchSize,
			Timeout:     cfg.RAG.Reconciliation.Timeout,
			Backoff:     cfg.RAG.Reconciliation.Backoff,
			Concurrency: cfg.RAG.Reconciliation.Concurrency,
		},
		application.Logger,
	)
	if err != nil {
		application.Logger.Error("build knowledge document reconciler", "error", err)
		os.Exit(1)
	}
	reconcileContext, stopReconciliation := context.WithCancel(context.Background())
	go reconciler.Run(reconcileContext)

	server := &http.Server{
		Addr:         cfg.HTTP.Address,
		Handler:      application.Router,
		ReadTimeout:  cfg.HTTP.ReadTimeout,
		WriteTimeout: cfg.HTTP.WriteTimeout,
		IdleTimeout:  cfg.HTTP.IdleTimeout,
	}

	go func() {
		application.Logger.Info("HTTP server started", "address", cfg.HTTP.Address)
		if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			application.Logger.Error("HTTP server failed", "error", err)
			os.Exit(1)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop

	shutdownContext, cancel := context.WithTimeout(context.Background(), cfg.HTTP.ShutdownTimeout)
	defer cancel()
	stopReconciliation()
	if err := reconciler.Wait(shutdownContext); err != nil {
		application.Logger.Error("knowledge document reconciler shutdown failed", "error", err)
	}
	if err := server.Shutdown(shutdownContext); err != nil {
		application.Logger.Error("HTTP server shutdown failed", "error", err)
		os.Exit(1)
	}
	application.Logger.Info("HTTP server stopped")
}

func newAuthService(database *platformdatabase.Database, jwtConfig config.JWTConfig) (*auth.Service, error) {
	tokens, err := auth.NewTokenManager(auth.TokenConfig{
		SigningKey: jwtConfig.Secret,
		Issuer:     jwtConfig.Issuer,
		Audience:   jwtConfig.Audience,
		TTL:        jwtConfig.TTL,
	})
	if err != nil {
		return nil, err
	}
	return auth.NewService(auth.NewRepository(database.GORM), tokens)
}
