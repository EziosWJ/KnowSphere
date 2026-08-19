package auth

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestRequireAdminRejectsAuthenticatedNonAdmin(t *testing.T) {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	router.Use(func(c *gin.Context) {
		c.Request = c.Request.WithContext(ContextWithPrincipal(c.Request.Context(), Principal{UserID: 7}))
		c.Next()
	})
	router.Use(RequireAdmin(currentUserStub{user: &CurrentUser{Roles: []CurrentUserRole{{RoleCode: "USER"}}}}))
	router.GET("/protected", func(c *gin.Context) { c.Status(http.StatusNoContent) })

	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/protected", nil))
	if response.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want %d", response.Code, http.StatusForbidden)
	}
}

func TestRequireAdminAllowsAdmin(t *testing.T) {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	router.Use(func(c *gin.Context) {
		c.Request = c.Request.WithContext(ContextWithPrincipal(c.Request.Context(), Principal{UserID: 1}))
		c.Next()
	})
	router.Use(RequireAdmin(currentUserStub{user: &CurrentUser{Roles: []CurrentUserRole{{RoleCode: "ADMIN"}}}}))
	router.GET("/protected", func(c *gin.Context) { c.Status(http.StatusNoContent) })

	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/protected", nil))
	if response.Code != http.StatusNoContent {
		t.Fatalf("status = %d, want %d", response.Code, http.StatusNoContent)
	}
}

type currentUserStub struct{ user *CurrentUser }

func (s currentUserStub) CurrentUser(context.Context, Principal) (*CurrentUser, error) {
	return s.user, nil
}
