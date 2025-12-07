import streamlit as st
import time
import requests
import pandas as pd
import pyotp 
from smartapi import SmartConnect
from datetime import datetime

# ==========================================
# 1. PAGE CONFIGURATION
# ==========================================
st.set_page_config(
    page_title="Gamma Blast Pro",
    page_icon="☢️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Neon/Dark UI Styles
st.markdown("""
    <style>
    .metric-card {
        background-color: #0e1117;
        border: 1px solid #303030;
        border-radius: 10px;
        padding: 20px;
        text-align: center;
    }
    .stSuccess { border: 1px solid #00ff00; }
    .stError { border: 1px solid #ff0000; }
    .stWarning { border: 1px solid #ffa500; }
    </style>
    """, unsafe_allow_html=True)

st.title("☢️ GAMMA BLAST PRO (with OI Trap Logic)")
st.markdown("### [ 100% Strategy: Price Action + OI Data + Gamma Strike ]")

# ==========================================
# 2. SIDEBAR LOGIN & CONTROLS
# ==========================================
with st.sidebar:
    st.header("🔐 Angel One Login")
    
    api_key = st.text_input("API Key", type="password")
    client_id = st.text_input("Client ID")
    password = st.text_input("Password", type="password")
    totp_secret = st.text_input("TOTP Secret Key", type="password")

    connect_btn = st.button("🔌 CONNECT SYSTEM")
    
    st.markdown("---")
    st.header("⚙️ Strategy Settings")
    # Rule 3: OI Trap Threshold
    min_oi_limit = st.number_input("Min Open Interest (Contracts)", 
                                  value=1000000, 
                                  step=100000, 
                                  help="Minimum OI required on strike to confirm Trap")
    
    gamma_price_min = st.number_input("Gamma Strike Min Price", value=15)
    gamma_price_max = st.number_input("Gamma Strike Max Price", value=30)

    if 'angel_api' not in st.session_state:
        st.session_state['angel_api'] = None

    if connect_btn:
        if not api_key or not client_id or not password or not totp_secret:
            st.error("❌ All fields are required!")
        else:
            try:
                smartApi = SmartConnect(api_key=api_key)
                try:
                    totp_obj = pyotp.TOTP(totp_secret).now()
                except:
                    st.error("Invalid TOTP Key!")
                    st.stop()
                
                data = smartApi.generateSession(client_id, password, totp_obj)
                
                if data['status']:
                    st.session_state['angel_api'] = smartApi
                    st.success("✅ Connected Successfully!")
                    time.sleep(1)
                    st.rerun()
                else:
                    st.error(f"❌ Login Failed: {data['message']}")
            except Exception as e:
                st.error(f"❌ Connection Error: {e}")

# ==========================================
# 3. HELPER FUNCTIONS (Includes OI Logic)
# ==========================================
@st.cache_resource
def get_master_data():
    try:
        url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
        response = requests.get(url)
        master_df = pd.DataFrame(response.json())
        master_df['expiry'] = pd.to_datetime(master_df['expiry'], errors='coerce')
        master_df['strike'] = pd.to_numeric(master_df['strike'], errors='coerce')
        return master_df
    except:
        return None

def get_oi_data(obj, token, symbol):
    """
    Fetches Open Interest (OI) for a specific token
    """
    try:
        # getQuote gives LTP, OI, Volume etc.
        quote = obj.getQuote("NFO", symbol, token)
        if quote['status'] and 'data' in quote:
            oi = int(quote['data']['oi'])
            return oi
        return 0
    except:
        return 0

def find_trapped_strike_token(master_df, spot_price, option_type):
    """
    Finds the ATM strike token to check OI Trap.
    """
    if master_df is None: return None, None
    
    today = pd.to_datetime(datetime.now().date())
    current_expiry_df = master_df[master_df['expiry'] >= today].sort_values('expiry')
    if current_expiry_df.empty: return None, None
    nearest_expiry = current_expiry_df.iloc[0]['expiry']
    
    # Check OI at the strike being broken (ATM)
    atm_strike = round(spot_price / 50) * 50
    symbol_suffix = "CE" if option_type == "CE" else "PE"
    
    try:
        row = master_df[
            (master_df['exch_seg'] == 'NFO') & 
            (master_df['name'] == 'NIFTY') & 
            (master_df['instrumenttype'] == 'OPTIDX') & 
            (master_df['expiry'] == nearest_expiry) & 
            (master_df['strike'] == atm_strike) & 
            (master_df['symbol'].str.endswith(symbol_suffix))
        ].iloc[0]
        return row['token'], row['symbol']
    except:
        return None, None

def get_gamma_strike(obj, master_df, spot_price, option_type, p_min, p_max):
    """
    Finds strike price between min and max (Rule 5)
    """
    if master_df is None: return None, None, 0
    
    today = pd.to_datetime(datetime.now().date())
    current_expiry_df = master_df[master_df['expiry'] >= today].sort_values('expiry')
    if current_expiry_df.empty: return None, None, 0
    nearest_expiry = current_expiry_df.iloc[0]['expiry']
    
    atm = round(spot_price / 50) * 50
    
    if option_type == "CE":
        strikes = [atm + i*50 for i in range(1, 6)] # Check next 5 strikes
        suffix = "CE"
    else:
        strikes = [atm - i*50 for i in range(1, 6)]
        suffix = "PE"
        
    best_token, best_symbol, best_ltp = None, None, 0
    ideal_price = (p_min + p_max) / 2
    min_diff = 1000
    
    for stk in strikes:
        try:
            row = master_df[
                (master_df['exch_seg'] == 'NFO') & 
                (master_df['name'] == 'NIFTY') & 
                (master_df['instrumenttype'] == 'OPTIDX') & 
                (master_df['expiry'] == nearest_expiry) & 
                (abs(master_df['strike'] - stk) < 1.0) & 
                (master_df['symbol'].str.endswith(suffix))
            ]
            if not row.empty:
                tok = row.iloc[0]['token']
                sym = row.iloc[0]['symbol']
                ltp = obj.ltpData("NFO", sym, tok)['data']['ltp']
                
                # Check if price is within user range
                if p_min <= ltp <= p_max:
                    diff = abs(ltp - ideal_price)
                    if diff < min_diff:
                        min_diff = diff
                        best_token, best_symbol, best_ltp = tok, sym, ltp
        except:
            continue
            
    return best_token, best_symbol, best_ltp

def get_nifty_range_1230_1330(obj, nifty_token):
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    from_time = f"{today_str} 12:30"
    to_time = f"{today_str} 13:30"
    
    try:
        historicParam={
            "exchange": "NSE",
            "symboltoken": nifty_token,
            "interval": "ONE_HOUR", 
            "fromdate": from_time, 
            "todate": to_time
        }
        cdata = obj.getCandleData(historicParam)
        if cdata['data']:
            high = cdata['data'][0][2]
            low = cdata['data'][0][3]
            return high, low, (high - low)
        return None, None, None
    except:
        return None, None, None

def log_trade(signal, symbol, oi, ltp, sl, tgt):
    new_data = {
        "Time": datetime.now().strftime("%H:%M:%S"),
        "Signal": signal,
        "Strike": symbol,
        "OI Trap": f"{oi:,}",
        "Price": ltp,
        "SL": sl,
        "Target": tgt
    }
    st.session_state['trade_log'] = pd.concat([st.session_state['trade_log'], pd.DataFrame([new_data])], ignore_index=True)

# ==========================================
# 4. MAIN LOGIC LOOP
# ==========================================
if 'trade_log' not in st.session_state:
    st.session_state['trade_log'] = pd.DataFrame(columns=["Time", "Signal", "Strike", "OI Trap", "Price", "SL", "Target"])

if st.session_state['angel_api']:
    obj = st.session_state['angel_api']
    
    if 'master_df' not in st.session_state:
        with st.spinner("Initializing Data..."):
            st.session_state['master_df'] = get_master_data()
    master_df = st.session_state['master_df']
    NIFTY_TOKEN = "99926000"
    
    col1, col2 = st.columns([3, 1])
    with col1: st.info("ℹ️ System Status: Ready to Scan")
    with col2: start_scan = st.toggle("START SCANNER", value=False)
    
    status = st.empty()
    metrics = st.empty()
    alert = st.empty()
    
    st.markdown("---")
    st.subheader("📜 Trade Log")
    log_table = st.empty()
    
    if 'range_h' not in st.session_state: st.session_state['range_h'] = None
    if 'range_l' not in st.session_state: st.session_state['range_l'] = None
    
    if start_scan:
        try:
            curr_time = datetime.now().strftime("%H:%M")
            
            # 1. WAIT FOR TIME
            if curr_time < "13:30":
                status.info(f"⏳ Waiting for 1:30 PM (Current: {curr_time})")
                
            # 2. CALCULATE RANGE
            elif st.session_state['range_h'] is None:
                status.warning("⚙️ Calculating Range...")
                h, l, diff = get_nifty_range_1230_1330(obj, NIFTY_TOKEN)
                if h:
                    st.session_state['range_h'] = h
                    st.session_state['range_l'] = l
                    if diff <= 50:
                        status.success(f"✅ Range Locked: {h}-{l} (Diff: {diff:.2f})")
                    else:
                        status.error(f"❌ Range Too Big ({diff}). No Trade.")
                        st.stop()
            
            # 3. LIVE MONITORING
            else:
                ltp = obj.ltpData("NSE", "Nifty 50", NIFTY_TOKEN)['data']['ltp']
                rh = st.session_state['range_h']
                rl = st.session_state['range_l']
                
                c1, c2, c3, c4 = metrics.columns(4)
                c1.metric("Nifty", ltp)
                c2.metric("Resistance", rh)
                c3.metric("Support", rl)
                c4.metric("OI Required", f"{min_oi_limit/100000:.1f}L")
                
                # --- CALL SIDE BREAKOUT ---
                if ltp > rh:
                    # RULE 3: CHECK OI TRAP
                    status.warning("⚠️ Breakout Detected! Checking OI...")
                    trap_token, trap_sym = find_trapped_strike_token(master_df, ltp, "CE")
                    
                    if trap_token:
                        oi = get_oi_data(obj, trap_token, trap_sym)
                        
                        if oi > min_oi_limit:
                            status.success(f"🔥 OI CONFIRMED ({oi:,})! Finding Gamma Strike...")
                            
                            # RULE 5: FIND STRIKE
                            g_tok, g_sym, g_ltp = get_gamma_strike(obj, master_df, ltp, "CE", gamma_price_min, gamma_price_max)
                            
                            if g_tok:
                                sl = round(g_ltp/2, 1)
                                tgt = round(g_ltp*2, 1)
                                alert.error(f"""
                                ### 🚀 GAMMA BLAST BUY CE
                                **Strike:** {g_sym} | **Price:** {g_ltp}
                                **OI Trapped:** {oi:,}
                                """)
                                log_trade("BUY CE", g_sym, oi, g_ltp, sl, tgt)
                                st.stop() # Signal fired, stop to avoid spam
                        else:
                            status.error(f"❌ False Breakout! OI ({oi:,}) < Threshold. Waiting...")
                
                # --- PUT SIDE BREAKDOWN ---
                elif ltp < rl:
                    status.warning("⚠️ Breakdown Detected! Checking OI...")
                    trap_token, trap_sym = find_trapped_strike_token(master_df, ltp, "PE")
                    
                    if trap_token:
                        oi = get_oi_data(obj, trap_token, trap_sym)
                        
                        if oi > min_oi_limit:
                            status.success(f"🔥 OI CONFIRMED ({oi:,})! Finding Gamma Strike...")
                            
                            g_tok, g_sym, g_ltp = get_gamma_strike(obj, master_df, ltp, "PE", gamma_price_min, gamma_price_max)
                            
                            if g_tok:
                                sl = round(g_ltp/2, 1)
                                tgt = round(g_ltp*2, 1)
                                alert.error(f"""
                                ### 🔻 GAMMA BLAST BUY PE
                                **Strike:** {g_sym} | **Price:** {g_ltp}
                                **OI Trapped:** {oi:,}
                                """)
                                log_trade("BUY PE", g_sym, oi, g_ltp, sl, tgt)
                                st.stop()
                        else:
                            status.error(f"❌ False Breakdown! OI ({oi:,}) < Threshold. Waiting...")
                
                else:
                    status.info(f"Scanning... Last Update: {datetime.now().strftime('%H:%M:%S')}")

        except Exception as e:
            status.error(f"Error: {e}")
            
        # Update Table
        if not st.session_state['trade_log'].empty:
            log_table.dataframe(st.session_state['trade_log'])
            csv = st.session_state['trade_log'].to_csv(index=False).encode('utf-8')
            st.download_button("📥 Download CSV", csv, "gamma_blast.csv", "text/csv")
            
        time.sleep(1)
        st.rerun()

else:
    st.info("👋 Please connect to Angel One first.")