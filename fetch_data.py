"""
Fetch TTS Dashboard data from Kusto and write to data.json.

Usage:
  python fetch_data.py                  # last 7 days (default)
  python fetch_data.py --days 30        # last 30 days

Authenticates via az login (AzureCliCredential) locally,
or via OIDC WorkloadIdentityCredential in GitHub Actions
(after azure/login action runs).
"""

import argparse
import json
from datetime import datetime, timedelta

from azure.kusto.data import KustoClient, KustoConnectionStringBuilder

KUSTO_CLUSTER  = "https://o365exowlm.westus.kusto.windows.net"
KUSTO_DATABASE = "O365ExoWLMMon"

# Columns returned as Kusto timespans — converted to decimal hours
TIMESPAN_COLS = {
    "TTI", "TTI_Semantic", "PrimaryLatency",
    "VectorizationDispatchLatency", "SubmissionDispatchLatency",
    "IndexingDispatchLatency", "DispatchTotal",
}


def get_client():
    kcsb = KustoConnectionStringBuilder.with_az_cli_authentication(KUSTO_CLUSTER)
    return KustoClient(kcsb)


def timespan_to_hours(val):
    """Convert a Kusto timespan value (timedelta or string) to decimal hours."""
    if val is None:
        return 0
    if isinstance(val, timedelta):
        return val.total_seconds() / 3600
    s = str(val).lstrip("-")
    days = 0
    dot = s.find(".")
    colon = s.find(":")
    if dot != -1 and (colon == -1 or dot < colon):
        days, s = int(s[:dot]), s[dot + 1:]
    parts = s.split(":")
    h   = int(parts[0])   if len(parts) > 0 else 0
    m   = int(parts[1])   if len(parts) > 1 else 0
    sec = float(parts[2]) if len(parts) > 2 else 0
    return days * 24 + h + m / 60 + sec / 3600


def build_query(start_time, end_time):
    return f"""let _viewStart = datetime({start_time});
let _viewEnd   = datetime({end_time});
let percentile = 99;
let percentileString = strcat(percentile, "%");
let copilotTenants = cluster("substratesearch.kusto.windows.net").database("SubstrateSearchExceptionEvent").MimirMetadata_Global
| where DeployRing in ("SIP", "DONMT", "WW")
| where IsMimirQueryEnabled == true
| distinct TenantId;
let ringFilter = (ring: string, tenantId: string) {{
    ring in ("SIP", "DONMT", "WW", "<null>") and tenantId in (copilotTenants)
}};
let isInitialCrawl = (crawlType: string, connectorType: string) {{
    crawlType == "FullContentCrawl" and
    connectorType in (
        "MicrosoftJiraConnector", "MicrosoftConfluenceConnector",
        "MicrosoftServiceNowKBConnector", "MicrosoftServiceNowCatalogConnector",
        "MicrosoftServiceNowTicketsConnector", "MicrosoftAzureDevOpsConnector",
        "MicrosoftGoogleDriveConnector", "MicrosoftSalesforceConnector")
}};
let getPercentile = (merged: dynamic, percentile: int) {{
    totimespan(percentiles_array_tdigest(merged, percentile)[0])
}};
let crawls = PrimaryLatency_Hourly_Global
| where Day >= _viewStart and Day < _viewEnd
| where isInitialCrawl(CrawlType, ConnectorType)
| distinct CrawlId;
let primaryCompletionTimeP100 = DpsSummaryV3_Hourly
| where CrawlId in (crawls)
| summarize durationMins=sum(TotalMinutes), totalRequests=sum(TotalRequests) by CrawlId
| extend DPS = totalRequests / durationMins / 60;
let crawlToConnSysId = DpsSummaryV3
| where CrawlId in (crawls)
| summarize ConnectionSystemId=any(ConnectionSystemId), ConnectionId=any(ConnectionId) by CrawlId;
let Primary = PrimaryLatency_Hourly_Global
| where Day >= _viewStart and Day < _viewEnd
| where ringFilter(Ring, TenantId)
| where isInitialCrawl(CrawlType, ConnectorType)
| summarize Merged=tdigest_merge(PrimaryLatencyTD) by ConnectorType, TenantId, CrawlId
| project Start=_viewStart, ConnectorType, TenantId, CrawlId,
    PrimaryLatency=getPercentile(Merged, percentile);
let Vectorization = VectorizationLatencies_Hourly_Global
| where Day >= _viewStart and Day < _viewEnd
| where ringFilter(Ring, TenantId)
| where isInitialCrawl(CrawlType, ConnectorType)
| summarize MergedDispatch=tdigest_merge(VectorizationDispatchLatency), MergedProcessing=tdigest_merge(VectorizationProcessingLatency) by ConnectorType, TenantId, CrawlId
| project Start=_viewStart, ConnectorType, TenantId, CrawlId,
    VectorizationDispatchLatency=getPercentile(MergedDispatch, percentile),
    VectorizationProcessingLatency=getPercentile(MergedProcessing, percentile);
let Submission = SubmissionSemanticLatency_Hourly_Global
| where Day >= _viewStart and Day < _viewEnd
| where ringFilter(Ring, TenantId)
| where isInitialCrawl(CrawlType, ConnectorType)
| summarize MergedDispatch=tdigest_merge(SubmissionDispatchLatency), MergedProcessing=tdigest_merge(SubmissionProcessingLatency) by ConnectorType, TenantId, CrawlId
| project Start=_viewStart, ConnectorType, TenantId, CrawlId,
    SubmissionDispatchLatency=getPercentile(MergedDispatch, percentile),
    SubmissionProcessingLatency=getPercentile(MergedProcessing, percentile);
let Delivery = DeliveryLatency_Daily_Global
| where Day >= _viewStart and Day < _viewEnd
| where Percentile == percentileString
| summarize sum(Multiplied), sum(RowCount)
| project Start=_viewStart, DeliveryLatency=(sum_Multiplied / sum_RowCount) * 1ms;
let MimirDispatch = MimirDispatchLatency_Hourly_Global
| where Day >= _viewStart and Day < _viewEnd
| where ringFilter(Ring, TenantId)
| where isInitialCrawl(CrawlType, ConnectorType)
| summarize Merged=tdigest_merge(IndexingDispatchLatency), Volume=sum(Volume) by ConnectorType, TenantId, CrawlId
| project Start=_viewStart, ConnectorType, TenantId, CrawlId,
    Volume, IndexingDispatchLatency=getPercentile(Merged, percentile);
let MimirProcessing = MimirProcessingLatency_Daily_Global
| where Day >= _viewStart and Day < _viewEnd
| summarize Merged=tdigest_merge(IndexingProcessingLatency)
| project Start=_viewStart, IndexingProcessingLatency=getPercentile(Merged, percentile);
let identityCrawls = cluster("gcsprodmdskusto.westus2.kusto.windows.net").database("gcsprodmdskustodb").EventTelemetry_Global
| where TIMESTAMP >= _viewStart and TIMESTAMP < _viewEnd
| where Environment == 'PROD' or TenantId == '72f988bf-86f1-41af-91ab-2d7cd011db47'
| where name contains 'CrawlSessionFinish'
| where CrawlScenario == 'Identity'
| where Value contains 'Duration'
| where CrawlType == 'Full'
| join kind=leftouter cluster("gcsprodmdskusto.westus2.kusto.windows.net").database("gcsprodmdskustodb").EnrichedTenantsProfile_View on TenantId
| where IsTestTenant == bool(false)
| extend duration_str = extract(@'Duration=([^,]+)', 1, Value)
| where isnotempty(duration_str)
| extend TTI_identity = totimespan(duration_str) / 1h
| summarize arg_max(TIMESTAMP, TTI_identity) by ConnectionSystemId;
union Primary
| join kind=inner (Vectorization)   on Start, ConnectorType, TenantId, CrawlId
| join kind=inner (Submission)      on Start, ConnectorType, TenantId, CrawlId
| join kind=leftouter (Delivery)    on Start
| join kind=inner (MimirDispatch)   on Start, ConnectorType, TenantId, CrawlId
| join kind=inner (MimirProcessing) on Start
| extend TTI_Semantic = iff(isempty(DeliveryLatency),
    PrimaryLatency + VectorizationDispatchLatency + VectorizationProcessingLatency + SubmissionDispatchLatency + SubmissionProcessingLatency + IndexingDispatchLatency + IndexingProcessingLatency,
    PrimaryLatency + VectorizationDispatchLatency + VectorizationProcessingLatency + SubmissionDispatchLatency + SubmissionProcessingLatency + DeliveryLatency + IndexingDispatchLatency + IndexingProcessingLatency)
| extend DispatchTotal = VectorizationDispatchLatency + SubmissionDispatchLatency + IndexingDispatchLatency
| extend VecPercentage   = (VectorizationDispatchLatency / DispatchTotal) * 100.0
| extend SubPercentage   = (SubmissionDispatchLatency    / DispatchTotal) * 100.0
| extend MimirPercentage = (IndexingDispatchLatency      / DispatchTotal) * 100.0
| extend MaxPercentage = max_of(VecPercentage, SubPercentage, MimirPercentage)
| extend Which = case(
    MaxPercentage == VecPercentage,   "Vectorization",
    MaxPercentage == SubPercentage,   "Submission",
    MaxPercentage == MimirPercentage, "Mimir",
    "Other")
| join kind=inner primaryCompletionTimeP100 on CrawlId
| join kind=leftouter crawlToConnSysId on CrawlId
| extend CrawlCategoryByVolume = case(
    totalRequests < 2000000, "Regular [1, 2M)",
    totalRequests < 5000000, "Medium [2M, 5M)",
    "Large 5M+")
| extend TTI = TTI_Semantic + durationMins * 1m
| extend PrimaryPercentage = (durationMins * 1m / TTI) * 100.0
| extend Which = case(MaxPercentage < PrimaryPercentage, "Primary", Which)
| join kind=leftouter (identityCrawls) on ConnectionSystemId
| project
    Which, TTI_Semantic, TTI, PrimaryLatency,
    VectorizationDispatchLatency, VecPercentage,
    SubmissionDispatchLatency, SubPercentage,
    IndexingDispatchLatency, MimirPercentage,
    DispatchTotal, MaxPercentage, PrimaryPercentage,
    ConnectorType, TenantId, CrawlId,
    ConnectionSystemId, ConnectionId,
    CrawlCategoryByVolume, totalRequests, durationMins,
    TTI_identity"""


def main():
    parser = argparse.ArgumentParser(description="Fetch TTS data from Kusto → data.json")
    parser.add_argument("--days", type=int, default=7, help="Number of days to look back (default: 7)")
    parser.add_argument("--output", default="data.json", help="Output file path (default: data.json)")
    args = parser.parse_args()

    end = datetime.utcnow()
    start = end - timedelta(days=args.days)
    start_time = start.strftime("%Y-%m-%d %H:%M:%S")
    end_time   = end.strftime("%Y-%m-%d %H:%M:%S")

    print(f"Querying Kusto: {start_time} to {end_time}")
    client   = get_client()
    response = client.execute(KUSTO_DATABASE, build_query(start_time, end_time))
    table    = response.primary_results[0]
    cols     = [col.column_name for col in table.columns]

    rows = []
    for row in table:
        obj = {}
        for i, col in enumerate(cols):
            val = row[i]
            obj[col] = timespan_to_hours(val) if col in TIMESPAN_COLS else val
        rows.append(obj)

    payload = {
        "generated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start_time":   start_time,
        "end_time":     end_time,
        "row_count":    len(rows),
        "rows":         rows,
    }

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(payload, f, default=str, separators=(",", ":"))

    print(f"Wrote {len(rows)} rows to {args.output}")


if __name__ == "__main__":
    main()
