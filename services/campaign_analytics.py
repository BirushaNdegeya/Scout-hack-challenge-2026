from datetime import datetime, timedelta, timezone

from database import campaigns as campaign_data
from services.campaigns import get_campaign, get_campaigns
from services.country_service import resolve_country
from services.property_catalog import task_labels

ANALYTICS_RETENTION_DAYS = 90


def _utc_today():
    return datetime.now(timezone.utc).date()


def record_campaign_view(campaign_id):
    campaign_data.record_campaign_view(
        campaign_id,
        _utc_today().isoformat(),
    )


def record_campaign_task_open(campaign_id, qid):
    campaign = get_campaign(
        campaign_id,
        include_unpublished=False,
        seed_if_empty=False,
    )
    if campaign is None:
        return False

    resolved = resolve_country(campaign["country"])
    if not resolved:
        return False

    return campaign_data.record_campaign_task_open(
        campaign_id,
        qid,
        resolved["name"],
        _utc_today().isoformat(),
    )


def get_campaign_analytics_report():
    today = _utc_today()
    period_start = today - timedelta(days=ANALYTICS_RETENTION_DAYS - 1)
    period_end_exclusive = today + timedelta(days=1)
    totals = campaign_data.list_campaign_analytics_totals(
        period_start.isoformat()
    )
    labels = task_labels()

    campaigns = []
    for campaign in get_campaigns(
        include_unpublished=True,
        seed_if_empty=False,
    ):
        campaign_totals = totals.get(
            campaign["id"],
            {"campaign_views": 0, "task_opens": 0},
        )
        resolved = resolve_country(campaign["country"])
        completion_counts = {}
        if resolved:
            completion_counts = campaign_data.list_resolved_campaign_task_breakdown(
                campaign["id"],
                resolved["name"],
                campaign["topic"],
                period_start.isoformat(),
                period_end_exclusive.isoformat(),
            )
        task_breakdown = [
            {
                "task_type": task_type,
                "label": labels.get(
                    task_type,
                    task_type.replace("_", " ").title(),
                ),
                "completions": completion_counts.get(task_type, 0),
            }
            for task_type in campaign["task_types"]
        ]
        campaigns.append(
            {
                "campaign_id": campaign["id"],
                "name": campaign["name"],
                "status": campaign["status"],
                "campaign_views": campaign_totals["campaign_views"],
                "task_opens": campaign_totals["task_opens"],
                "task_completions": sum(
                    item["completions"] for item in task_breakdown
                ),
                "task_breakdown": task_breakdown,
            }
        )

    return {
        "period_start": period_start.isoformat(),
        "period_end": today.isoformat(),
        "campaigns": campaigns,
    }
