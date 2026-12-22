# Signal channels

Use the generated endpoints through the SDK session. The session refreshes the JWT on a
`401` for authenticated calls. Your application controls publishing, offers, single-use
codes, subscriptions, and delivery polling.

```python
from qtsurfer.api.client.api.signal_channels import list_signal_subscriptions
from qtsurfer.api.client.models import SignalSubscriptionList
from qtsurfer_sdk import auth

session = auth()
response = session.call(lambda client: list_signal_subscriptions.sync_detailed(client=client))
if not isinstance(response.parsed, SignalSubscriptionList):
    raise RuntimeError(f"Subscription list failed with HTTP {response.status_code}")
for subscription in response.parsed.subscriptions:
    print(subscription.subscription_id, subscription.state)
```

Public channel discovery and the secret-path webhook use the API client's unauthenticated
`Client`. Keep webhook paths and unredeemed codes private. Delivery records omit the source
and notice data until their scheduled time. Once due, a delivered notice may pass its `data`
(up to 32 entries) to the strategy through the attachment. Use `session.get_live_run_deliveries`
to see deliveries across subscriptions for a specific run.

A notice's `ref` deduplicates sends until the existing notice expires. A retry before expiry can
reuse the same `ref`. The same value after expiry creates a new notice. A run uses the data of
the original attachment if another notice targets an instrument it already reads.

Set `dedupe_minutes` on the generated `SignalSubscriptionRunRequest` to skip repeats
for the same source on that subscription's run. A skipped delivery reports `DUPLICATE` and
leaves the existing attachment in place. Omit the field for a new feed without a window or
when leaving an existing setting alone. Pass `0` to turn it off.

An existing active or expired subscription to a channel can produce `409 ALREADY_SUBSCRIBED`
on redeem without consuming the code. Renew an expired subscription with a code for its offer.
To switch offers, cancel the current subscription and redeem the new code.

Read the [API guide](https://www.qtsurfer.com/docs/developers/api/signals) for the full
publisher and subscriber workflows, scopes and errors.


When sending notice data through the generated client, values may be strings, numbers or booleans.
The server preserves key case and converts scalar values to text before storing them. Keys that
differ only by case are refused.
