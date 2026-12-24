"""Password length bounds shared without importing application settings."""

# Keep this module constants-only. Configuration imports these bounds while
# password_policy imports configuration lazily, avoiding an import cycle.
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
