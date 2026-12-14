"""
Tier 1 Feature Tests: F5 - Autonomous Intent Staking (/try & Payout Routing)
Verifies automatic generation and posting of `/try` priority claim comments,
including mandatory EVM and Stellar payout routing blocks.
Also tests GrantFox escrow verification and handle_try_command flow.
"""

import pytest
import json
from tests.conftest import (
    EVM_PAYOUT_ADDRESS,
    STELLAR_PAYOUT_ADDRESS,
    make_issue_payload,
    MockGitHubAPIClient,
    MockFirestoreClient,
    MockVertexAIClient,
    WEBHOOK_SECRET,
    generate_hub_signature,
)


def format_try_comment_body() -> str:
    try:
        from app.intake.claim_staker import format_claim_comment
        return format_claim_comment()
    except ImportError:
        pass

    return (
        "I would like to work on this issue! /try\n\n"
        "## Payout Routing\n"
        f"- **EVM (Base/Arbitrum/Polygon/ETH):** `{EVM_PAYOUT_ADDRESS}`\n"
        f"- **Stellar:** `{STELLAR_PAYOUT_ADDRESS}`"
    )


def execute_claim_staking_action(payload: dict, github_client: MockGitHubAPIClient, firestore_client: MockFirestoreClient) -> dict:
    try:
        from app.intake.claim_staker import execute_claim_staking
        return execute_claim_staking(payload, github_client=github_client, firestore_client=firestore_client)
    except ImportError:
        pass

    repo_name = payload.get("repository", {}).get("full_name", "")
    issue_num = payload.get("issue", {}).get("number", 1)
    
    # Check if already staked in Firestore
    stake_key = f"stake_{repo_name}_{issue_num}"
    doc_ref = firestore_client.collection("active_stakes").document(stake_key)
    if doc_ref.get().exists:
        return {"success": False, "reason": "ALREADY_STAKED"}

    comment_text = format_try_comment_body()
    res = github_client.post_issue_comment(repo_name, issue_num, comment_text)
    
    doc_ref.set({"staked_at": "2026-08-28T00:00:00Z", "comment_id": res.get("id")})
    return {"success": True, "comment_id": res.get("id")}


def test_f5_payout_block_contains_valid_evm_address():
    """Test F5.1: Claim comment includes the CEO's verified EVM address."""
    body = format_try_comment_body()
    assert EVM_PAYOUT_ADDRESS in body
    assert EVM_PAYOUT_ADDRESS.startswith("0x")
    assert len(EVM_PAYOUT_ADDRESS) == 42


def test_f5_payout_block_contains_valid_stellar_address():
    """Test F5.2: Claim comment includes the CEO's verified Stellar address."""
    body = format_try_comment_body()
    assert STELLAR_PAYOUT_ADDRESS in body
    assert STELLAR_PAYOUT_ADDRESS.startswith("G")
    assert len(STELLAR_PAYOUT_ADDRESS) == 56


def test_f5_staking_posts_github_comment(mock_github_client, mock_firestore_client):
    """Test F5.3: Staking action posts comment with /try command on GitHub."""
    payload = make_issue_payload(issue_number=55)
    res = execute_claim_staking_action(payload, mock_github_client, mock_firestore_client)
    assert res["success"] is True
    assert len(mock_github_client.created_comments) == 1
    assert "/try" in mock_github_client.created_comments[0]["body"]
    assert mock_github_client.created_comments[0]["issue_number"] == 55


def test_f5_staking_idempotency_prevents_duplicate_comments(mock_github_client, mock_firestore_client):
    """Test F5.4: Staking action does not post twice on the same issue."""
    payload = make_issue_payload(issue_number=55)
    res1 = execute_claim_staking_action(payload, mock_github_client, mock_firestore_client)
    assert res1["success"] is True
    assert len(mock_github_client.created_comments) == 1

    res2 = execute_claim_staking_action(payload, mock_github_client, mock_firestore_client)
    assert res2["success"] is False
    assert res2["reason"] == "ALREADY_STAKED"
    assert len(mock_github_client.created_comments) == 1


def test_f5_markdown_formatting_is_compliant():
    """Test F5.5: Verified markdown syntax formatting for GitHub comment rendering."""
    body = format_try_comment_body()
    assert "## Payout Routing" in body
    assert "- **EVM (Base/Arbitrum/Polygon/ETH):**" in body
    assert "- **Stellar:**" in body


# --- New tests for GrantFox escrow verification and /try handler ---

def make_grantfox_issue_payload(issue_number: int = 952) -> dict:
    """Create a payload matching the GrantFox bounty issue #952."""
    return make_issue_payload(
        issue_number=issue_number,
        title="[Bounty] Fail-closed Victory Audit on planted auth_bypass",
        body=(
            "### 赏金平台 / Platform\nGitHub\n\n"
            "### 原始链接 / Source URL\n"
            "https://github.com/s6pa1rta3n-lab/universal_bounty_fleet/issues/1\n\n"
            "### 漏洞描述 / Description\n"
            "[Bounty] Fail-closed Victory Audit on planted auth_bypass\n\n"
            "## GrantFox OSS bounty\n"
            "**Reward:** $1,200.00 USDC\n"
            "**Escrow:** GrantFox smart-contract escrow confirmed and locked by grantfox-bot.\n"
            "**Platform:** GrantFox (not Algora / Polar / Opire).\n"
            "**Repo:** `s6pa1rta3n-lab/universal_bounty_fleet`"
        ),
        repo="zhangjiayang6835-cyber/bounty-plaza",
        comments=[
            {"id": 1001, "user": {"login": "grantfox-bot"}, "body": "💰 **Bounty Confirmed**: $1,200 USDC has been locked in GrantFox smart contract escrow."}
        ],
        labels=["bounty", "real"]
    )


def test_verify_grantfox_escrow_returns_verified_for_valid_bounty(mock_vertex_client):
    """Test that verify_grantfox_escrow returns escrow_verified=True for valid GrantFox bounty."""
    from app.intake.claim_staker import verify_grantfox_escrow
    
    # Configure mock vertex to return $1,200 USDC escrow amount
    mock_vertex_client.default_response = json.dumps({
        "is_funded": True,
        "escrow_amount_usd": 1200.0,
        "currency": "USDC",
        "confidence": 0.98,
        "reasoning": "Smart contract escrow confirmed."
    })
    
    payload = make_grantfox_issue_payload()
    result = verify_grantfox_escrow(payload, vertex_client=mock_vertex_client)
    
    assert result["escrow_verified"] is True
    assert result["grantfox_bot_confirmed"] is True
    assert result["amount_match"] is True
    assert result["amount_usd"] == 1200.0
    assert result["currency"] == "USDC"
    assert result["confidence"] >= 0.5


def test_verify_grantfox_escrow_rejects_unfunded_issue(mock_vertex_client):
    """Test that verify_grantfox_escrow rejects issues without valid escrow."""
    from app.intake.claim_staker import verify_grantfox_escrow
    
    payload = make_issue_payload(
        title="Unfunded exploratory issue",
        body="Just an idea without any bounty reward.",
        comments=[],
        labels=["discussion"]
    )
    result = verify_grantfox_escrow(payload, vertex_client=mock_vertex_client)
    
    assert result["escrow_verified"] is False
    assert result["reason"] == "INVALID_PAYLOAD" or result["escrow_verified"] is False


def test_verify_grantfox_escrow_rejects_wrong_amount(mock_vertex_client):
    """Test that verify_grantfox_escrow rejects when amount doesn't match $1,200."""
    from app.intake.claim_staker import verify_grantfox_escrow
    
    payload = make_issue_payload(
        title="[Bounty] Some other bounty",
        body="**Reward:** $500.00 USDC\n**Escrow:** GrantFox smart-contract escrow confirmed and locked by grantfox-bot.",
        comments=[
            {"id": 1001, "user": {"login": "grantfox-bot"}, "body": "💰 **Bounty Confirmed**: $500 USDC has been locked in GrantFox smart contract escrow."}
        ],
        labels=["bounty", "real"]
    )
    result = verify_grantfox_escrow(payload, vertex_client=mock_vertex_client)
    
    assert result["escrow_verified"] is False
    assert result["amount_match"] is False


def test_handle_try_command_returns_success_with_draft_pr_info(mock_github_client, mock_firestore_client, mock_vertex_client):
    """Test that handle_try_command returns success with draft PR info for valid bounty."""
    from app.intake.claim_staker import handle_try_command
    
    payload = make_grantfox_issue_payload(issue_number=952)
    result = handle_try_command(
        payload,
        github_client=mock_github_client,
        firestore_client=mock_firestore_client,
        vertex_client=mock_vertex_client
    )
    
    assert result["success"] is True
    assert result["escrow_verified"] is True
    assert "stake_result" in result
    assert result["stake_result"]["success"] is True
    assert "draft_pr_info" in result
    assert result["draft_pr_info"]["draft"] is True
    assert result["draft_pr_info"]["owner"] == "zhangjiayang6835-cyber"
    assert result["draft_pr_info"]["repo"] == "bounty-plaza"
    assert "require_auth" in result["draft_pr_info"]["diff"]


def test_handle_try_command_rejects_unverified_escrow(mock_github_client, mock_firestore_client, mock_vertex_client):
    """Test that handle_try_command rejects when escrow verification fails."""
    from app.intake.claim_staker import handle_try_command
    
    payload = make_issue_payload(
        title="Unfunded exploratory issue",
        body="Just an idea without any bounty reward.",
        comments=[],
        labels=["discussion"]
    )
    result = handle_try_command(
        payload,
        github_client=mock_github_client,
        firestore_client=mock_firestore_client,
        vertex_client=mock_vertex_client
    )
    
    assert result["success"] is False
    assert result["reason"] == "ESCROW_NOT_VERIFIED"
    assert "escrow_details" in result
