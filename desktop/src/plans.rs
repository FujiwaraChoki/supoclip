//! Compare the same public offers as the web app. Billing changes require a browser
//! session and confirmation in Settings. A desktop token never goes to that site.

use crate::{
    api::{Api, Billing, Error, Result, agent, read},
    store::{Loaded, Store},
};
use hayai::{Signal, signal};
use serde::Deserialize;
use std::time::Duration;

#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Offer {
    pub id: String,
    pub name: String,
    pub price_monthly: String,
    pub price_annual: String,
    pub minute_limit: u32,
    pub resolution: String,
    pub youtube_max_minutes: u32,
    pub highlights: Vec<String>,
}

fn team(b: &Billing) -> bool {
    b.plan == "team" || b.workspace_type.as_deref() == Some("team")
}

fn can_compare(b: &Billing) -> bool {
    b.monetization_enabled && !team(b)
        && (b.plan == "free" || !matches!(b.subscription_provider.as_deref(), Some("apple" | "affiliate")))
}

impl Offer {
    /// The desktop only links to actions that Settings can offer for this account.
    pub fn can_choose(&self, b: &Billing, yearly: bool) -> bool {
        if !matches!(self.id.as_str(), "pro" | "scale") || !can_compare(b) {
            return false;
        }
        let provider = b.subscription_provider.as_deref();
        if matches!(b.subscription_status.as_deref(), Some("past_due" | "unpaid" | "incomplete")) {
            return false;
        }
        if b.plan == "free" || provider == Some("grant") {
            return true;
        }
        if provider != Some("stripe") || !matches!(b.subscription_status.as_deref(), Some("active" | "trialing")) {
            return false;
        }
        // Existing annual subscribers keep their interval on upgrade.
        (self.id == "scale" && b.plan == "pro" && (yearly || b.billing_interval.as_deref() != Some("year")))
            || (self.id == b.plan && yearly && b.billing_interval.as_deref() == Some("month") && b.cancel_at.is_none())
    }

    fn selection(&self, b: &Billing, yearly: bool) -> Option<String> {
        self.can_choose(b, yearly).then(|| {
            let interval = if yearly { "year" } else { "month" };
            format!("/settings?desktopPlan={}&interval={interval}#plan", self.id)
        })
    }
}

impl Api {
    pub fn offers(&self) -> Result<Vec<Offer>> {
        #[derive(Deserialize)]
        struct Catalog {
            plans: Vec<Offer>,
        }
        let unavailable = || Error::Here("Prices are unavailable here. Open your plan in the browser to see current offers.".into());
        let response = agent().get(format!("{}/api/desktop", self.server.app.trim_end_matches('/')))
            .config().timeout_global(Some(Duration::from_secs(15))).build().call().map_err(|_| unavailable())?;
        // A 401 from the public website says nothing about the API session.
        let Catalog { plans } = read(response).map_err(|_| unavailable())?;
        let price = |value: &str| value.bytes().all(|c| c.is_ascii_digit() || c == b'.')
            && value.parse::<f64>().is_ok_and(|n| n.is_finite() && n > 0.0);
        if plans.is_empty() || plans.iter().any(|p| {
            !matches!(p.id.as_str(), "pro" | "scale") || !price(&p.price_monthly) || !price(&p.price_annual)
        }) {
            return Err(unavailable());
        }
        Ok(plans)
    }
}

#[derive(Clone, Copy)]
pub struct Plans {
    pub offers: Signal<Vec<Offer>>,
    pub loaded: Signal<Loaded>,
    loading: Signal<bool>,
}
impl Plans {
    pub(crate) fn new() -> Self {
        Self { offers: signal(Vec::new()), loaded: signal(Loaded::Not), loading: signal(false) }
    }
    pub(crate) fn clear(self) {
        self.offers.set(Vec::new());
        self.loaded.set(Loaded::Not);
        self.loading.set(false);
    }
}

impl Store {
    pub fn load_plans(self) {
        let plans = self.plans;
        if self.api().is_none() || plans.loading.peek() {
            return;
        }
        plans.loading.set(true);
        plans.loaded.set(Loaded::Not);
        self.ask(Api::billing, move |result| {
            let billing = match result {
                Ok(b) => b,
                Err(e) => {
                    plans.clear();
                    plans.loaded.set(Loaded::Failed(e.to_string()));
                    return;
                }
            };
            let compare = can_compare(&billing);
            self.apply_billing(billing);
            if !compare {
                plans.clear();
                plans.loaded.set(Loaded::Yes);
                return;
            }
            self.ask(Api::offers, move |result| {
                plans.loading.set(false);
                match result {
                    Ok(offers) => {
                        plans.offers.set(offers);
                        plans.loaded.set(Loaded::Yes);
                    }
                    Err(e) => {
                        plans.offers.set(Vec::new());
                        plans.loaded.set(Loaded::Failed(e.to_string()));
                    }
                }
            });
        });
    }

    pub fn choose_plan(self, offer: &Offer, yearly: bool) {
        if let Some(path) = self.billing.peek().and_then(|b| offer.selection(&b, yearly)) {
            self.web(&path);
        }
    }

    pub fn manage_plan(self) {
        let b = self.billing.peek();
        if b.as_ref().is_some_and(|b| !b.monetization_enabled) {
            return;
        }
        self.web(if b.as_ref().is_some_and(team) { "/settings/team" } else { "/settings#plan" });
    }
}
