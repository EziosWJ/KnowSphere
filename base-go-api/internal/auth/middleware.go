package auth

import (
	"context"
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"

	platformhttp "github.com/EziosWJ/base-project-golang/base-go-api/internal/platform/http"
)

// BearerMiddleware accepts exactly a Bearer token, normalizes its scheme for
// the Service, and propagates the authenticated identity through context.Context.
func BearerMiddleware(authenticator Authenticator) gin.HandlerFunc {
	return func(c *gin.Context) {
		token, ok := normalizedBearerToken(c.GetHeader("Authorization"))
		if !ok {
			writeUnauthorized(c)
			return
		}

		principal, err := authenticator.Authenticate(c.Request.Context(), token)
		if err != nil {
			writeUnauthorized(c)
			return
		}

		ctx := ContextWithPrincipal(c.Request.Context(), principal)
		ctx = platformhttp.ContextWithUserID(ctx, principal.UserID)
		c.Request = c.Request.WithContext(ctx)
		c.Next()
	}
}

// AdminAuthorizer is the application-facing role lookup seam. Roles remain
// database-backed and are deliberately not copied into JWT claims.
type AdminAuthorizer interface {
	CurrentUser(context.Context, Principal) (*CurrentUser, error)
}

// RequireAdmin allows only identities carrying the built-in ADMIN role.
func RequireAdmin(authorizer AdminAuthorizer) gin.HandlerFunc {
	return func(c *gin.Context) {
		principal, ok := PrincipalFromContext(c.Request.Context())
		if !ok {
			writeUnauthorized(c)
			return
		}
		current, err := authorizer.CurrentUser(c.Request.Context(), principal)
		if err != nil {
			writeUnauthorized(c)
			return
		}
		for _, role := range current.Roles {
			if role.RoleCode == "ADMIN" {
				c.Next()
				return
			}
		}
		platformhttp.AbortError(c, http.StatusForbidden, platformhttp.CodeForbidden, "需要 ADMIN 权限", nil)
	}
}

func normalizedBearerToken(value string) (string, bool) {
	parts := strings.Fields(value)
	if len(parts) != 2 || !strings.EqualFold(parts[0], "Bearer") || parts[1] == "" {
		return "", false
	}
	return "Bearer " + parts[1], true
}

func writeUnauthorized(c *gin.Context) {
	platformhttp.AbortError(c, http.StatusUnauthorized, platformhttp.CodeUnauthorized, ErrUnauthenticated.Error(), nil)
}
