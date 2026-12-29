//! Public prices come from the signed-in server's website. Checkout stays in its browser session.
mod common;

use common::*;
use hayai::{Request, col, testing::TestApp};
use serde_json::{Value, json};
use std::{cell::Cell, rc::Rc};
use supoclip_desktop::{
    api::{Api, Billing, Error, Server},
    plans::Offer,
    store::{Loaded, Place, Session, Store},
};

fn creator() -> Value {
    json!({
        "id": "scale", "name": "Creator", "priceMonthly": "29.50", "priceAnnual": "295",
        "minuteLimit": 1500, "youtubeMaxMinutes": 180, "resolution": "1080p",
        "highlights": ["Priority processing"]
    })
}

#[test]
fn personal_plans_respect_payment_and_provider_restrictions() {
    let offer: Offer = serde_json::from_value(creator()).unwrap();
    let mut billing = Billing { monetization_enabled: true, plan: "free".into(), ..Default::default() };
    assert!(offer.can_choose(&billing, true));
    billing.workspace_type = Some("team".into());
    assert!(!offer.can_choose(&billing, true));
    billing.workspace_type = None;
    billing.subscription_status = Some("past_due".into());
    assert!(!offer.can_choose(&billing, false));
    billing.plan = "pro".into();
    billing.subscription_status = Some("active".into());
    billing.subscription_provider = Some("apple".into());
    assert!(!offer.can_choose(&billing, true));
    billing.subscription_provider = Some("stripe".into());
    billing.billing_interval = Some("year".into());
    assert!(offer.can_choose(&billing, true));
    assert!(!offer.can_choose(&billing, false));
    billing.plan = "scale".into();
    assert!(!offer.can_choose(&billing, true));
    billing.billing_interval = Some("month".into());
    assert!(offer.can_choose(&billing, true));
    billing.cancel_at = Some("2030-01-01".into());
    assert!(!offer.can_choose(&billing, true));
}

#[test]
fn unsupported_catalogs_leave_the_api_session_alone() {
    for answer in [json!({}), json!({"plans": []}), {
        let mut invalid = creator();
        invalid["id"] = json!("pro&interval=month");
        json!({"plans":[invalid]})
    }] {
        let web = Fake::new(move |_, _| data(answer.clone()));
        let api = Api::new(Server { app: web.at.clone(), ..web.server() }, tokens(), false);
        assert!(matches!(api.offers(), Err(Error::Here(_))));
    }
    let web = Fake::new(|_, _| refuse(401, json!("Not signed in")));
    let api = Api::new(Server { app: web.at.clone(), ..web.server() }, tokens(), false);
    assert!(matches!(api.offers(), Err(Error::Here(_))));
}

fn open(web: &Fake, enabled: bool) -> (TestApp, Store) {
    let api = Fake::new(move |a, _| match a.path.as_str() {
        "/tasks/billing/summary" => data(json!({"plan": "free", "monetization_enabled": enabled})),
        _ => data(json!({})),
    });
    let api = Api::new(Server { app: web.at.clone(), ..api.server() }, tokens(), false);
    let store: Rc<Cell<Option<Store>>> = Rc::default();
    let save = store.clone();
    let mut app = TestApp::new(800.0, 600.0, move || {
        let s = Store::new(None);
        s.session.set(Session::In(api));
        save.set(Some(s));
        s.place.set(Place::Plan);
        col()
    });
    let s = store.get().unwrap();
    app.wait_background();
    assert_eq!(s.plans.loaded.peek(), Loaded::Yes);
    (app, s)
}

#[test]
fn selecting_a_plan_opens_settings_without_charging_or_sending_credentials() {
    let web = Fake::new(|_, _| data(json!({"plans": [creator()]})));
    let (mut app, s) = open(&web, true);
    let offer = &s.plans.offers.peek()[0];
    assert_eq!(offer.price_annual, "295");
    s.choose_plan(offer, true);
    app.settle();
    let expected = format!("{}/settings?desktopPlan=scale&interval=year#plan", web.at);
    assert!(app.requests.iter().any(|r| matches!(r, Request::OpenUrl(url) if url == &expected)));
    let calls = web.log.lock().unwrap();
    assert_eq!(calls.len(), 1);
    assert_eq!(calls[0].path, "/api/desktop");
    assert_eq!(calls[0].method, "GET");
    assert_eq!(calls[0].header("authorization"), None);
}

#[test]
fn self_hosted_without_monetization_never_requests_prices() {
    let web = Fake::new(|_, _| refuse(404, json!("No catalog")));
    let (mut app, s) = open(&web, false);
    assert!(s.plans.offers.peek().is_empty());
    s.manage_plan();
    s.choose_plan(&serde_json::from_value(creator()).unwrap(), false);
    app.settle();
    assert!(!app.requests.iter().any(|r| matches!(r, Request::OpenUrl(_))));
    assert!(web.log.lock().unwrap().is_empty());
}
