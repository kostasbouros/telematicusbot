"""python -m eva_api.mint_token: a new random service token and its SHA-256. Put the hash in the API environment
(EVA_API_CHAT_TOKEN_SHA256 or EVA_API_ADMIN_TOKEN_SHA256) and the token in the caller's. The token is shown once."""
import hashlib
import secrets


def main():
    token = secrets.token_urlsafe(32)
    print(f"token:  {token}\nsha256: {hashlib.sha256(token.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
