"""Singapore public prices. Preserve units, first tier and usage-type identifiers."""

import re

from tv5_measure import ThreadPoolExecutor, base, check, json, region, s


def load(code):
    rules = {
        "AWSLambda": r"^APS1-(Lambda-GB-Second|Request)$",
        "AmazonS3": "^APS1-(TimedStorage-ByteHrs|Requests-Tier[12])$",
        "AmazonApiGateway": "HttpRequest$",
        "AmazonCloudWatch": "AlarmMonitorUsage|DataProcessing-Bytes$",
        "AmazonECR": "Storage|Timed|Bytes",
        "AmazonTextract": "Expense|Forms|Tables",
        "AmazonStates": "Transition",
        "AmazonDynamoDB": "RequestUnits",
        "AWSQueueService": "Requests",
        "AmazonSES": "Recipients|Message|SendEmail",
    }
    items = []
    filters = [{"Type": "TERM_MATCH", "Field": "regionCode", "Value": region}]
    for page in p.get_paginator("get_products").paginate(
        ServiceCode=code, Filters=filters, PaginationConfig={"PageSize": 100}
    ):
        for rec in page["PriceList"]:
            data = json.loads(rec)
            usage = data["product"]["attributes"]["usagetype"]
            if not re.search(rules[code], usage, re.I):
                continue
            for term in data["terms"]["OnDemand"].values():
                for v in term["priceDimensions"].values():
                    if v["beginRange"] == "0":
                        items.append(
                            [
                                usage,
                                v["unit"],
                                v["pricePerUnit"]["USD"],
                                v["description"],
                            ]
                        )
    print(code, len(items), flush=True)
    return code, items


if __name__ == "__main__":
    check()
    p = s.client("pricing", region_name="us-east-1")
    with ThreadPoolExecutor(3) as ex:
        items = dict(
            ex.map(
                load,
                [
                    "AWSLambda",
                    "AmazonECR",
                    "AmazonStates",
                    "AmazonTextract",
                    "AmazonApiGateway",
                    "AmazonCloudWatch",
                    "AmazonS3",
                    "AmazonDynamoDB",
                    "AWSQueueService",
                    "AmazonSES",
                ],
            )
        )
    (base / "price-list.json").write_text(json.dumps(items, indent=2))
