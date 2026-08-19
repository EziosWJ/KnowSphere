package knowledgebase

import (
	"strings"
	"testing"
)

func TestEncodeULIDUsesCanonical130BitLayout(t *testing.T) {
	const alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

	if got := encodeULID([16]byte{}, alphabet); got != strings.Repeat("0", 26) {
		t.Fatalf("zero ULID = %q", got)
	}

	var maximum [16]byte
	for i := range maximum {
		maximum[i] = 0xff
	}
	if got := encodeULID(maximum, alphabet); got != "7"+strings.Repeat("Z", 25) {
		t.Fatalf("maximum ULID = %q, want canonical 7ZZ... layout", got)
	}
}
