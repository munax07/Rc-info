#!/usr/bin/env python3
"""
PolicyBoss Auto Quote API - Final (bike/car auto-detect + captcha)
Usage:
  python policyboss.py --debug HR33K6105
  python policyboss.py
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from typing import Optional

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

PB_BASE = "https://api.policyboss.com:5443"
PB_URL_CAR = "https://www.policyboss.com/car-insurance"
PB_URL_BIKE = "https://www.policyboss.com/two-wheeler-insurance"
CLIENT_KEY = "CLIENT-CNTP6NYE-CU9N-DUZW-CSPI-SH1IS4DOVHB9"
SECRET_KEY = "SECRET-HZ07QRWY-JIBT-XRMQ-ZP95-J0RWP3DYRACW"
SITEKEY = "6Lf7onMpAAAAABM6ZBf1iWJsUhQgNIkffKe87sI-"

PB_HDRS = {
    "host": "api.policyboss.com:5443",
    "sec-ch-ua-platform": '"Android"',
    "save-data": "on",
    "user-agent": ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/150.0.0.0 Mobile Safari/537.36"),
    "accept": "application/json, text/plain, */*",
    "sec-ch-ua": '"Not;A=Brand";v="8", "Chromium";v="150", "Google Chrome";v="150"',
    "content-type": "application/json; charset=UTF-8",
    "sec-ch-ua-mobile": "?1",
    "origin": "https://www.policyboss.com",
    "sec-fetch-site": "same-site",
    "sec-fetch-mode": "cors",
    "sec-fetch-dest": "empty",
    "referer": "https://www.policyboss.com/",
    "accept-language": "en-GB,en-US;q=0.9,en;q=0.8",
    "priority": "u=1, i",
}

UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/150.0.0.0 Mobile Safari/537.36")

BROWSER_TIMEOUT = int(os.getenv("BROWSER_TIMEOUT", "240"))


def log(msg: str, level: str = "*") -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{level}] {msg}", file=sys.stderr, flush=True)


def is_termux() -> bool:
    return "com.termux" in os.environ.get("PREFIX", "") or os.path.isdir(
        "/data/data/com.termux/files/usr"
    )


def norm_reg(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def parse_regno(raw: str) -> Optional[dict]:
    s = norm_reg(raw)
    m = re.match(r"^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$", s)
    if not m:
        return None
    r1, r2, r3, r4 = m.group(1), m.group(2), m.group(3), m.group(4)
    return {
        "registration_no_1": r1,
        "registration_no_2": r2,
        "registration_no_3": r3,
        "registration_no_4": r4,
        "regno_rtocode": f"{r1}-{r2}",
        "registration_no": f"{r1}-{r2}-{r3}-{r4}",
        "rto_code": f"{r1}{r2.zfill(2)}",
    }


def pb_post(path: str, body: dict, bearer: Optional[str] = None, timeout: int = 45) -> dict:
    h = dict(PB_HDRS)
    h["content-length"] = str(len(json.dumps(body)))
    if bearer:
        h["authorization"] = f"bearer {bearer}"
    log(f"API POST {path} (bearer={'yes' if bearer else 'no'})")
    r = requests.post(PB_BASE + path, headers=h, json=body, timeout=timeout)
    log(f"API {path} -> HTTP {r.status_code}")
    try:
        return {"status": r.status_code, "json": r.json()}
    except Exception:
        return {"status": r.status_code, "json": {"raw": r.text[:500]}}


STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
Object.defineProperty(navigator, 'languages', {get: () => ['en-IN','en']});
window.chrome = { runtime: {} };
"""


def solve_captcha_capsolver() -> Optional[str]:
    key = os.getenv("CAPSOLVER_KEY", "").strip()
    if not key:
        log("CAPSOLVER_KEY not set", "!")
        return None
    log("capsolver: createTask...")
    task = {
        "clientKey": key,
        "task": {
            "type": "ReCaptchaV2TaskProxyLess",
            "websiteURL": PB_URL_CAR,
            "websiteKey": SITEKEY,
            "isInvisible": False,
        },
    }
    try:
        r = requests.post("https://api.capsolver.com/createTask", json=task, timeout=30).json()
        if r.get("errorId"):
            log(f"capsolver error: {r.get('errorDescription')}", "!")
            return None
        tid = r["taskId"]
        for _ in range(45):
            time.sleep(4)
            res = requests.post("https://api.capsolver.com/getTaskResult",
                                json={"clientKey": key, "taskId": tid}, timeout=30).json()
            if res.get("status") == "ready":
                tok = res["solution"]["gRecaptchaResponse"]
                log(f"capsolver SOLVED (len={len(tok)})")
                return tok
            if res.get("errorId"):
                log(f"capsolver poll error: {res.get('errorDescription')}", "!")
                return None
        log("capsolver timeout", "!")
        return None
    except Exception as e:
        log(f"capsolver exception: {e}", "!")
        return None


def solve_captcha_2captcha() -> Optional[str]:
    key = os.getenv("TWOCAPTCHA_KEY", "").strip()
    if not key:
        log("TWOCAPTCHA_KEY not set", "!")
        return None
    log("2captcha: submit...")
    try:
        r = requests.post("http://2captcha.com/in.php", data={
            "key": key, "method": "userrecaptcha",
            "googlekey": SITEKEY, "pageurl": PB_URL_CAR, "json": 1,
        }, timeout=30).json()
        if r.get("status") != 1:
            log(f"2captcha submit error: {r.get('request')}", "!")
            return None
        cid = r["request"]
        for _ in range(30):
            time.sleep(5)
            res = requests.get("http://2captcha.com/res.php", params={
                "key": key, "action": "get", "id": cid, "json": 1
            }, timeout=30).json()
            if res.get("status") == 1:
                tok = res["request"]
                log(f"2captcha SOLVED (len={len(tok)})")
                return tok
            if res.get("request") != "CAPCHA_NOT_READY":
                log(f"2captcha poll error: {res.get('request')}", "!")
                return None
        log("2captcha timeout", "!")
        return None
    except Exception as e:
        log(f"2captcha exception: {e}", "!")
        return None


def solve_captcha_any() -> Optional[str]:
    return solve_captcha_capsolver() or solve_captcha_2captcha()


async def _worker_async(regno: str, headed: bool = False) -> dict:
    captured = {
        "srns": [], "bearer": None, "summary": None, "initiate": None,
        "captcha": None, "vehicle_info": None, "vehicle_type": None,
    }

    if is_termux() and headed:
        headed = False

    log("worker starting...")
    if is_termux():
        from amv_playwright import async_playwright_termux, launch as amv_launch
        pw_ctx = async_playwright_termux()
    else:
        from playwright.async_api import async_playwright
        pw_ctx = async_playwright()

    async with pw_ctx as p:
        log("launching chromium...")
        if is_termux():
            browser = await amv_launch(p, headless=True, single_process=True)
        else:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-accelerated-2d-canvas",
                    "--no-zygote",
                    "--single-process",
                ],
            )

        try:
            ctx = await browser.new_context(
                user_agent=UA, locale="en-IN", timezone_id="Asia/Kolkata",
                viewport={"width": 412, "height": 915},
                is_mobile=True, has_touch=True,
            )
            await ctx.add_init_script(STEALTH_JS)
            page = await ctx.new_page()

            def on_request(req):
                try:
                    if "policyboss" in req.url and any(
                        k in req.url for k in ("/quote/", "/vahan", "/vehicle")
                    ):
                        log(f"REQ {req.method} {req.url[:120]}", "R")
                        auth = req.headers.get("authorization", "")
                        if auth.lower().startswith("bearer "):
                            captured["bearer"] = auth.split(" ", 1)[1].strip()
                            log(f"captured BEARER (len={len(captured['bearer'])})", "R")
                        post = req.post_data
                        if post:
                            try:
                                j = json.loads(post)
                                srn = j.get("search_reference_number")
                                if srn and srn not in captured["srns"]:
                                    captured["srns"].append(srn)
                                    log(f"captured SRN: {srn}", "R")
                            except Exception:
                                pass
                except Exception:
                    pass

            async def on_response(resp):
                try:
                    if "policyboss" in resp.url and any(
                        k in resp.url for k in ("/quote/", "/vahan", "/vehicle")
                    ):
                        log(f"RESP {resp.status} {resp.url[:120]}", "P")
                    if "/quote/pb_vehicle_info" in resp.url and resp.status == 200:
                        j = await resp.json()
                        captured["vehicle_info"] = j
                        log(f"pb_vehicle_info captured: keys={list(j.keys())[:6]}", "P")
                    if "recaptcha" in resp.url and "userverify" in resp.url:
                        body = await resp.text()
                        if "03AG" in body:
                            captured["captcha"] = body[:600]
                            log(f"captcha token in response (len={len(body)})", "P")
                    if "/quote/premium_summary" in resp.url and resp.status == 200:
                        j = await resp.json()
                        captured["summary"] = j
                        s = ((j.get("Summary") or {}).get("Request_Unique_Id")
                             or j.get("search_reference_number"))
                        if s and s not in captured["srns"]:
                            captured["srns"].append(s)
                    elif "/quote/premium_initiate" in resp.url and resp.status == 200:
                        captured["initiate"] = await resp.json()
                except Exception:
                    pass

            page.on("request", on_request)
            page.on("response", on_response)

            # STEP 1: goto
            log(f"STEP 1: goto {PB_URL_CAR}")
            resp = await page.goto(PB_URL_CAR, wait_until="domcontentloaded", timeout=45000)
            log(f"STEP 1 done: HTTP {resp.status if resp else 'none'}")
            await page.wait_for_timeout(3000)
            await page.screenshot(path="pb_step1_load.png")

            # STEP 2: fill vehicle number
            log("STEP 2: filling vehicle number...")
            target_norm = norm_reg(regno)
            filled = False
            for sel in ('input#regno', 'input[id*="regno"]'):
                try:
                    el = await page.query_selector(sel)
                    if not el or not await el.is_visible():
                        continue
                    await el.click(timeout=3000)
                    await el.fill("")
                    await el.type(regno, delay=40)
                    val = await el.input_value()
                    log(f"filled {sel} -> value='{val}'")
                    if norm_reg(val) == target_norm:
                        filled = True
                        break
                except Exception as e:
                    log(f"fill {sel} error: {e}", "!")

            if not filled:
                log("COULD NOT FILL vehicle number!", "!")
                return captured

            await page.wait_for_timeout(1000)

            # STEP 3: CAPTCHA checkbox (iframe ke andar)
            log("STEP 3: handling iframe reCAPTCHA...")
            try:
                tok = solve_captcha_any()
                if tok:
                    log("injecting solved captcha token...")
                    await page.evaluate(
                        """(tok) => {
                            document.querySelectorAll('textarea[name="g-recaptcha-response"]')
                              .forEach(t => { t.style.display='block'; t.value = tok; });
                            if (typeof ___grecaptcha_cfg !== 'undefined') {
                                try {
                                    const clients = ___grecaptcha_cfg.clients;
                                    for (const k in clients) {
                                        const c = clients[k];
                                        for (const k2 in c) {
                                            if (c[k2] && c[k2].callback) {
                                                c[k2].callback(tok);
                                            }
                                        }
                                    }
                                } catch(e) {}
                            }
                        }""", tok
                    )
                    captured["captcha"] = tok
                    await page.wait_for_timeout(2000)
                else:
                    log("No API key — clicking iframe checkbox...")
                    for fr in page.frames:
                        if "recaptcha" in (fr.url or ""):
                            try:
                                anchor = fr.locator("#recaptcha-anchor, .recaptcha-checkbox")
                                await anchor.first.click(timeout=5000)
                                log("checkbox clicked")
                                await page.wait_for_timeout(5000)
                                await page.screenshot(path="pb_step3_after_cb.png")
                                break
                            except Exception:
                                continue
            except Exception as e:
                log(f"captcha step error: {e}", "!")

            # STEP 4: View Quote
            log("STEP 4: clicking View Quote...")
            for btn in (
                'button:has-text("View Quote")',
                'button:has-text("View Quotes")',
                'button:has-text("Get Quotes")',
            ):
                try:
                    await page.click(btn, timeout=3000)
                    log(f"clicked: {btn}")
                    break
                except Exception:
                    continue

            # STEP 4.5: wait for pb_vehicle_info
            log("STEP 4.5: waiting for pb_vehicle_info...")
            for _ in range(15):
                if captured["vehicle_info"]:
                    log("vehicle_info received!")
                    break
                await page.wait_for_timeout(1000)

            # STEP 4.6: check for red error message
            try:
                body_text = await page.inner_text("body")
                if "belongs to product Bike" in body_text or "belongs to product Bike" in (captured.get("vehicle_info") or {}).get("message", ""):
                    log("BIKE detected on car page! Redirecting to two-wheeler...", "!")
                    captured["vehicle_type"] = "bike"
                    # Try two-wheeler URL
                    log(f"goto {PB_URL_BIKE}")
                    await page.goto(PB_URL_BIKE, wait_until="domcontentloaded", timeout=45000)
                    await page.wait_for_timeout(3000)
                    # Fill again on bike page
                    for sel in ('input#regno', 'input[id*="regno"]', 'input[name="bike_number"]'):
                        try:
                            el = await page.query_selector(sel)
                            if not el or not await el.is_visible():
                                continue
                            await el.click(timeout=3000)
                            await el.fill("")
                            await el.type(regno, delay=40)
                            log(f"bike page filled {sel}")
                            break
                        except Exception:
                            continue
                    # captcha again
                    for fr in page.frames:
                        if "recaptcha" in (fr.url or ""):
                            try:
                                anchor = fr.locator("#recaptcha-anchor, .recaptcha-checkbox")
                                await anchor.first.click(timeout=5000)
                                log("bike page checkbox clicked")
                                await page.wait_for_timeout(4000)
                                break
                            except Exception:
                                continue
                    # View Quote on bike page
                    for btn in ('button:has-text("View Quote")', 'button:has-text("Get Quotes")'):
                        try:
                            await page.click(btn, timeout=3000)
                            log(f"bike page clicked: {btn}")
                            break
                        except Exception:
                            continue
            except Exception as e:
                log(f"vehicle type check error: {e}", "!")

            # STEP 5: wait for SRN/bearer/summary
            log("STEP 5: waiting up to 45s for SRN/bearer/summary...")
            for i in range(45):
                if captured["bearer"] and captured["srns"] and captured["summary"]:
                    log(f"all captured at {i}s")
                    break
                if i % 5 == 0:
                    log(f"waiting... {i}s | srn={len(captured['srns'])} "
                        f"bearer={bool(captured['bearer'])} summary={bool(captured['summary'])}")
                await page.wait_for_timeout(1000)

            await page.screenshot(path="pb_step5_after_wait.png")
            log("screenshot: pb_step5_after_wait.png")
            log(f"FINAL: srns={captured['srns']} bearer={'yes' if captured['bearer'] else 'no'} "
                f"summary={'yes' if captured['summary'] else 'no'} vehicle_type={captured['vehicle_type']}")
            return captured
        finally:
            log("closing browser...")
            await browser.close()


def run_browser_worker(regno: str, headed: bool = False) -> dict:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    args = [sys.executable, os.path.abspath(__file__), "--worker", regno]
    if headed and not is_termux():
        args.append("--headed")
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1, env=env
    )
    for line in proc.stderr:
        print(line, end="", file=sys.stderr, flush=True)
    proc.wait()
    stdout = proc.stdout.read()
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except Exception:
                continue
    return {"error": f"worker exited rc={proc.returncode}, no JSON"}


def extract_quotes(list_resp: dict) -> dict:
    summary = list_resp.get("Summary") or {}
    responses = list_resp.get("Response") or []
    quotes = []
    for item in responses:
        ins = item.get("Insurer") or {}
        pb = item.get("Premium_Breakup") or {}
        od = pb.get("own_damage") or {}
        liab = pb.get("liability") or {}
        quotes.append({
            "insurer_id": item.get("Insurer_Id"),
            "insurer_name": ins.get("Insurer_Name"),
            "final_premium": pb.get("final_premium"),
            "od_premium": od.get("od_final_premium"),
            "tp_premium": liab.get("tp_final_premium"),
            "error_code": item.get("Error_Code"),
            "error_msg": item.get("Error_Msg"),
        })
    return {
        "request_unique_id": summary.get("Request_Unique_Id"),
        "crn": summary.get("PB_CRN"),
        "idv_min": summary.get("Idv_Min"),
        "idv_max": summary.get("Idv_Max"),
        "premium_min": summary.get("Premium_Min"),
        "premium_max": summary.get("Premium_Max"),
        "quotes": quotes,
    }


@app.get("/health")
def health():
    return jsonify({"ok": True, "ts": int(time.time())})


@app.post("/api/quote")
def route_quote():
    body = request.get_json(silent=True) or {}
    raw_reg = (body.get("vehicle_number") or body.get("registration_no")
               or body.get("regno") or "").strip()
    if not raw_reg:
        return jsonify({"success": False, "error": "vehicle_number required"}), 400
    parts = parse_regno(raw_reg)
    if not parts:
        return jsonify({"success": False, "error": f"invalid vehicle_number: {raw_reg}"}), 400

    bearer = request.headers.get("X-PB-Bearer") or body.get("bearer") or None
    srn = body.get("search_reference_number") or body.get("srn") or None

    log(f"=== /api/quote {parts['registration_no']} ===")
    try:
        if not (bearer and srn):
            browser_data = run_browser_worker(parts["registration_no"])
            if browser_data.get("error"):
                return jsonify({"success": False, "stage": "browser_capture",
                                "error": browser_data["error"]}), 502
            bearer = bearer or browser_data.get("bearer")
            if not srn and browser_data.get("srns"):
                srn = browser_data["srns"][0]

        if not srn or not bearer:
            return jsonify({
                "success": False, "stage": "browser_capture",
                "error": "SRN/bearer missing after browser flow",
                "srn": srn, "bearer": bool(bearer),
            }), 502

        sum_res = pb_post("/quote/premium_summary", {
            "search_reference_number": srn,
            "secret_key": SECRET_KEY, "client_key": CLIENT_KEY,
        })
        if sum_res["status"] != 200:
            return jsonify({"success": False, "stage": "summary",
                            "error": f"HTTP {sum_res['status']}",
                            "summary_response": sum_res["json"]}), 502

        summary_json = sum_res["json"]
        req = summary_json.get("Request") or {}
        veh = (summary_json.get("Master") or {}).get("Vehicle") or {}

        initiate_payload = {
            "product_id": int(req.get("product_id") or 1),
            "vehicle_id": int(req.get("vehicle_id") or veh.get("Vehicle_ID") or 0),
            "client_id": int(req.get("client_id") or 2),
            "rto_id": int(req.get("rto_id") or 0),
            "vehicle_insurance_type": req.get("vehicle_insurance_type") or "renew",
            "vehicle_registration_date": req.get("vehicle_registration_date") or "",
            "vehicle_manf_date": req.get("vehicle_manf_date") or "",
            "policy_expiry_date": req.get("policy_expiry_date") or "",
            "prev_insurer_id": int(req.get("prev_insurer_id") or 1),
            "vehicle_registration_type": "individual",
            "vehicle_ncb_current": str(req.get("vehicle_ncb_current") or "0"),
            "is_claim_exists": req.get("is_claim_exists") or "no",
            "method_type": "Premium", "execution_async": "yes",
            "electrical_accessory": 0, "non_electrical_accessory": 0,
            "registration_no": req.get("registration_no") or parts["registration_no"],
            "regno_rtocode": req.get("regno_rtocode") or parts["regno_rtocode"],
            "is_llpd": "no", "is_ll_emp": "no", "is_antitheft_fit": "no",
            "is_external_bifuel": "no", "is_aai_member": "no",
            "pa_unnamed_passenger_si": "0",
            "fuel_type": req.get("fuel_type") or veh.get("Fuel_Name") or "PETROL",
            "external_bifuel_type": "", "external_bifuel_value": "0",
            "pa_owner_driver_si": 1500000, "is_pa_od": "yes",
            "insured_no_of_kms": "0", "is_having_valid_dl": "no",
            "is_opted_standalone_cpa": "yes", "pa_paid_driver_si": "0",
            "first_name": req.get("first_name") or "",
            "middle_name": req.get("middle_name") or "",
            "mobile": req.get("mobile") or "9999999999",
            "email": req.get("email") or "abc@gmail.com",
            "crn": int(req.get("crn") or 0),
            "voluntary_deductible": "0",
            "ss_id": 0, "fba_id": "", "sub_fba_id": 0,
            "geo_lat": 0, "geo_long": 0,
            "ip_city_state": "", "agent_source": "",
            "vehicle_expected_idv": 0,
            "app_version": "PolicyBoss.com",
            "vehicle_insurance_subtype": "1CH_0TP",
            "secret_key": SECRET_KEY, "client_key": CLIENT_KEY,
            "is_breakin": "yes", "is_inspection_done": "no",
            "is_policy_exist": "yes", "client_name": "PolicyBoss",
            "udid": str(req.get("udid") or ""),
            "is_financed": "no", "is_fastlane_rto": "yes",
            "search_reference_number": srn,
            "is_oslc": "no", "oslc_si": 0,
            "last_name": req.get("last_name") or "",
            "ui_source": "UI24", "is_quick_quote": "no",
            "chassis_number": req.get("chassis_number") or "",
            "engin_number": req.get("engine_number") or req.get("engin_number") or "",
            "customer_name": req.get("customer_name") or "",
            "permanent_pincode": req.get("permanent_pincode") or "",
            "pucc_number": req.get("pucc_number") or "",
            "pucc_end_date": req.get("pucc_end_date") or "",
            "is_ownership_transfer": "no",
            "previous_policy_number": req.get("previous_policy_number") or "",
            "pay_as_you_drive": "no", "is_garage_benefit": "no",
            "is_helmet_cover": "no", "helmet_cover_si": 0,
            "quote_od_discount": "0",
            "is_ll_occupants": "no", "is_pa_occupants": "no",
            "odometer_red": 0, "posp_erp_id": 0,
            "is_fastlane_manufacture": "yes", "is_fastlane_registration": "yes",
            "is_tppd": "no",
            "visitor_id": str(req.get("visitor_id") or 6730184),
            "search_from": "diy", "addon_applied": "no",
            "is_recommended_vehicle": "no",
            "vahan_cc_slab": req.get("vahan_cc_slab") or "1000_TO_1500",
            "vahan_full": req.get("vahan_full") or "",
            "vahan_source": req.get("vahan_source") or "Surepass",
            "match_vehicle_full": req.get("match_vehicle_full") or "",
        }

        init_res = pb_post("/quote/premium_initiate", initiate_payload, bearer=bearer)
        init_json = init_res["json"]
        if init_res["status"] != 200 or not (init_json.get("Summary") or {}).get("Request_Unique_Id"):
            return jsonify({
                "success": False, "stage": "premium_initiate",
                "error": init_json.get("Msg") or "initiate failed",
                "initiate_response": init_json,
                "search_reference_number": srn,
            }), 502

        new_srn = init_json["Summary"]["Request_Unique_Id"]
        list_res = pb_post("/quote/premium_list_db", {
            "search_reference_number": new_srn,
            "secret_key": SECRET_KEY, "client_key": CLIENT_KEY,
        })

        return jsonify({
            "success": True, "developer": "MRJI",
            "vehicle_number": parts["registration_no"],
            "search_reference_number": new_srn,
            "crn": init_json["Summary"].get("crn"),
            "vehicle_context": {
                "vehicle_id": req.get("vehicle_id"),
                "rto_id": req.get("rto_id"),
                "make": req.get("vehicle_make_name") or veh.get("Make_Name"),
                "model": veh.get("Model_Name"),
                "variant": veh.get("Variant_Name"),
                "fuel": req.get("fuel_type") or veh.get("Fuel_Name"),
                "cc": veh.get("Cubic_Capacity"),
                "chassis_number": req.get("chassis_number"),
                "engine_number": req.get("engine_number"),
                "customer_name": req.get("customer_name"),
                "reg_date": req.get("vehicle_registration_date"),
                "manf_date": req.get("vehicle_manf_date"),
            },
            "quote_summary": extract_quotes(list_res["json"]),
        })
    except Exception as e:
        log(f"EXCEPTION: {e}", "!")
        return jsonify({"success": False, "error": str(e)}), 500


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--worker":
        reg = sys.argv[2]
        headed = "--headed" in sys.argv
        try:
            result = asyncio.run(_worker_async(reg, headed=headed))
            print(json.dumps(result, default=str))
        except Exception as e:
            log(f"worker fatal: {e}", "!")
            print(json.dumps({"error": str(e)}))
        sys.exit(0)

    if len(sys.argv) >= 3 and sys.argv[1] == "--debug":
        reg = sys.argv[2]
        log(f"=== DEBUG RUN for {reg} ===")
        parts = parse_regno(reg)
        if not parts:
            log("invalid regno", "!")
            sys.exit(1)
        result = run_browser_worker(parts["registration_no"])
        print(json.dumps(result, indent=2, default=str))
        sys.exit(0)

    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")),
            debug=False, threaded=False)
