import logging
import os
import time
import unittest
from unittest.mock import patch

from electoral_db.auth import (
    AuthConfigurationError,
    LoginRateLimiter,
    ROOT_ADMIN_TOKEN_ISSUER,
    REGULAR_TOKEN_ISSUER,
    RateLimitExceededError,
    TokenValidationError,
    authorized_interfaces,
    decode_jwt_hs256,
    default_interface_for,
    encode_jwt_hs256,
    get_auth_jwt_secret,
    get_root_admin_jwt_secret,
    hash_password_with_new_salt,
    interfaces_from_legacy_portals_and_role,
    legacy_role_for_interfaces,
    log_security_event,
    verify_password,
)


class AuthPrimitivesTests(unittest.TestCase):
    def test_password_hash_and_verification(self) -> None:
        hashed, salt_hex = hash_password_with_new_salt("CorrectHorseBatteryStaple!9")
        self.assertEqual(len(salt_hex), 32)
        self.assertTrue(verify_password("CorrectHorseBatteryStaple!9", hashed, salt_hex))
        self.assertFalse(verify_password("WrongPassword", hashed, salt_hex))
        self.assertFalse(verify_password("CorrectHorseBatteryStaple!9", hashed, "not-hex"))
        self.assertFalse(verify_password("", hashed, salt_hex))

    def test_jwt_encode_decode_signature_and_expiry(self) -> None:
        secret = "unit-test-secret-0123456789abcdef0123456789"
        now = int(time.time())
        token = encode_jwt_hs256(
            {
                "iss": REGULAR_TOKEN_ISSUER,
                "actor_type": "user",
                "sub": "42",
                "tv": 1,
                "iat": now,
                "exp": now + 60,
            },
            secret,
        )
        claims = decode_jwt_hs256(
            token,
            secret,
            expected_issuer=REGULAR_TOKEN_ISSUER,
            expected_actor_type="user",
        )
        self.assertEqual(claims["sub"], "42")

        with self.assertRaises(TokenValidationError):
            decode_jwt_hs256(token + "tamper", secret)

        with self.assertRaises(TokenValidationError):
            decode_jwt_hs256(
                token,
                secret,
                expected_issuer=ROOT_ADMIN_TOKEN_ISSUER,
                expected_actor_type="root_admin",
            )

        expired = encode_jwt_hs256(
            {
                "iss": REGULAR_TOKEN_ISSUER,
                "actor_type": "user",
                "sub": "42",
                "tv": 1,
                "iat": now - 120,
                "exp": now - 1,
            },
            secret,
        )
        with self.assertRaises(TokenValidationError):
            decode_jwt_hs256(expired, secret)

    def test_jwt_secrets_must_exist_and_be_distinct(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(AuthConfigurationError):
                get_auth_jwt_secret()
            with self.assertRaises(AuthConfigurationError):
                get_root_admin_jwt_secret()

        same = "shared-secret-value-0123456789abcdef0123456789"
        with patch.dict(os.environ, {"AUTH_JWT_SECRET": same, "ROOT_ADMIN_JWT_SECRET": same}, clear=True):
            with self.assertRaises(AuthConfigurationError):
                get_root_admin_jwt_secret()

    def test_rate_limiter_blocks_repeated_failures(self) -> None:
        limiter = LoginRateLimiter(window_seconds=60, max_attempts_per_user_ip=3, max_attempts_per_ip=5)
        for _ in range(3):
            limiter.check_allowed("regular", "127.0.0.1", "alice")
            limiter.record_failure("regular", "127.0.0.1", "alice")

        with self.assertRaises(RateLimitExceededError):
            limiter.check_allowed("regular", "127.0.0.1", "ALICE")

        limiter.reset_user("regular", "127.0.0.1", "alice")
        limiter.check_allowed("regular", "127.0.0.1", "alice")

    def test_security_log_sanitizes_control_chars(self) -> None:
        with self.assertLogs("electoral_db.security", level=logging.INFO) as logs:
            log_security_event(
                "login",
                actor_type="user",
                username="alice\r\nforged=1",
                outcome="failed",
                client_ip="127.0.0.1",
                reason="bad_credentials",
            )
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("\n", logs.output[0])
        self.assertIn("username=aliceforged=1", logs.output[0])

    def test_authorized_interfaces_are_independent(self) -> None:
        self.assertEqual(authorized_interfaces({"analytics": ["admin"]}), ["analytics"])
        self.assertEqual(authorized_interfaces({"caller": ["admin"]}), ["caller_admin"])
        self.assertEqual(authorized_interfaces({"caller": ["caller"]}), ["caller"])
        self.assertEqual(
            authorized_interfaces({"analytics": ["admin"], "caller": ["admin"]}),
            ["analytics", "caller_admin"],
        )
        self.assertEqual(
            authorized_interfaces({"analytics": ["admin"], "caller": ["caller"]}),
            ["analytics", "caller"],
        )
        self.assertEqual(
            authorized_interfaces({"caller": ["admin", "caller"]}),
            ["caller_admin", "caller"],
        )
        self.assertEqual(
            authorized_interfaces({"analytics": ["admin"], "caller": ["admin", "caller"]}),
            ["analytics", "caller_admin", "caller"],
        )
        # No inheritance: caller admin alone never yields caller workspace
        self.assertNotIn("caller", authorized_interfaces({"caller": ["admin"]}))
        self.assertNotIn("caller_admin", authorized_interfaces({"analytics": ["admin"]}))

    def test_legacy_portal_role_mapping_does_not_invent_workspace(self) -> None:
        self.assertEqual(
            interfaces_from_legacy_portals_and_role(["caller"], "admin"),
            ["caller_admin"],
        )
        self.assertEqual(
            interfaces_from_legacy_portals_and_role(["caller"], "caller"),
            ["caller"],
        )
        self.assertEqual(
            interfaces_from_legacy_portals_and_role(["analytics", "caller"], "admin"),
            ["analytics", "caller_admin"],
        )
        self.assertEqual(legacy_role_for_interfaces(["caller"]), "caller")
        self.assertEqual(legacy_role_for_interfaces(["caller_admin"]), "admin")
        self.assertEqual(default_interface_for(["caller", "analytics"]), "analytics")
