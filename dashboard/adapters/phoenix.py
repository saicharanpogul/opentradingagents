"""Phoenix (https://phoenix.trade) perps, traded from your own Phoenix account on Solana.

This is not the Fortell adapter. Fortell runs its own accounts on Phoenix through its API;
here every order is a Solana transaction on YOUR Phoenix trader account.

Keys. A Phoenix trader account has two signers (docs: phoenix/collateral-and-accounts/accounts):
the wallet ``authority``, which can deposit and WITHDRAW, and a ``position_authority``, which
can only place and cancel orders and manage stops. This adapter takes the second one and
refuses the first, so a key stolen from this computer cannot move collateral out.
One-time setup, done outside this app: from your main wallet, set the account's position
authority to a fresh wallet (the ``DelegateTrader`` instruction, docs: sdk/accounts
#set-position-authority) and send that fresh wallet a little SOL for network fees. Then
connect with Wallet address = your main wallet's public address and Trading key = the fresh
wallet's secret key. What is left: the trading key can still place bad trades.

How an order travels. Phoenix's API builds the instructions (``POST /v1/ix/...``). The adapter
checks that the only signer they ask for is the trading key, puts them in a Solana
transaction, signs it here and sends it to a Solana RPC, which simulates it before it is
accepted. Phoenix has no relay for trades.

Margin. The API builds market orders for ISOLATED positions only (one subaccount per position,
funded from your cross account), so every position opened here is isolated.

Signing is ed25519, which the standard library lacks. ``cryptography`` (OpenSSL: audited and
constant-time) is installed on first use into the same private folder as CCXT, rather than a
hand-written curve that would sign money moves.

Symbols: ``BTCUSDT`` and ``BTCUSDC`` mean Phoenix's ``BTC``; ``AAPL`` and ``EURUSD`` are names of
their own (see ``providers.phoenix.market``).
"""
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Dict, List, Optional, Tuple

from dashboard.adapters import AdapterError, BaseAdapter, NoFillError, ProtectionError
from dashboard.providers.phoenix import market as phoenix_symbol

API = "https://perp-api.phoenix.trade"
DEFAULT_RPC = "https://api.mainnet-beta.solana.com"
QUOTE_LOTS_PER_USD = Decimal(1_000_000)        # USDC has 6 decimals
MAX_TX_BYTES = 1232                            # Solana's packet limit for one transaction
MIN_FEE_SOL = 0.01                             # fees plus rent for the first stop-loss account
CLOSE_SLIPPAGE_PCT = 5.0                       # getting out matters more than the price
MARGIN_HEADROOM = Decimal("1.10")              # moved into the isolated account; the rest returns
CONFIRM_POLLS = 150                            # 1 s apart: a blockhash lives about 60-90 s
STATE_POLLS = 10
KINDS = {"crypto": "perp", "equities": "stock", "commodities": "commodity", "fx": "fx"}


class Refused(AdapterError):
    """Solana or Phoenix refused the transaction: it did not execute."""


# ---------------------------------------------------------------------- base58

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + out


def b58decode(text: str) -> bytes:
    n = 0
    for c in text:
        i = _B58.find(c)
        if i < 0:
            raise ValueError("not base58")
        n = n * 58 + i
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\0" * (len(text) - len(text.lstrip("1"))) + body


def address(text: str) -> str:
    """A Solana public address, checked: 32 bytes of base58."""
    try:
        ok = len(b58decode(text)) == 32
    except ValueError:
        ok = False
    if not ok:
        raise AdapterError("the wallet address is not a Solana address")
    return text


def short(addr: str) -> str:
    return f"{addr[:4]}…{addr[-4:]}"


# ---------------------------------------------------------------------- the trading key

def parse_key(text: str) -> Tuple[bytes, Optional[bytes]]:
    """(seed, public key) from what wallets export: base58 text, or the Solana CLI's list of
    64 numbers. Errors never quote the text, which is the secret itself."""
    bad = AdapterError("the trading key must be a Solana secret key: base58 text, or a list "
                       "of 64 numbers like the Solana CLI writes")
    text = (text or "").strip()
    try:
        raw = bytes(json.loads(text)) if text.startswith("[") else b58decode(text)
    except Exception:  # noqa: BLE001 - any parse error says the same, without the text
        raise bad from None
    if len(raw) == 64:
        return raw[:32], raw[32:]
    if len(raw) == 32:
        return raw, None
    raise bad


def lib_dir():
    from .ccxt_connector import lib_dir as ccxt_lib
    return ccxt_lib()


def _ed25519():
    """cryptography's Ed25519 key class, installed into the private lib folder on first use."""
    import importlib
    p = str(lib_dir())
    if p not in sys.path:
        sys.path.insert(0, p)
    sys.path_importer_cache.pop(p, None)
    importlib.invalidate_caches()
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        lib_dir().mkdir(parents=True, exist_ok=True)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "--target", p, "cryptography"], capture_output=True, text=True)
        if r.returncode != 0:
            raise AdapterError("could not install the signing library (cryptography): "
                               + (r.stderr.strip().splitlines() or ["unknown error"])[-1]) from None
        importlib.invalidate_caches()
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey


class Signer:
    """Holds the trading key and signs with it. Nothing else in the adapter sees the key."""

    def __init__(self, seed: bytes, public: Optional[bytes] = None):
        key_cls = _ed25519()
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        self._key = key_cls.from_private_bytes(seed)
        self.public = self._key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        if public is not None and public != self.public:
            raise AdapterError("the trading key is damaged: its two halves do not match")

    def sign(self, message: bytes) -> bytes:
        return self._key.sign(message)

    def __repr__(self):
        return f"<Signer {short(b58encode(self.public))}>"


# ---------------------------------------------------------------------- transactions

def compact_u16(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def compile_message(payer: str, instructions: List[Dict], blockhash: str) -> bytes:
    """A legacy Solana message. Accounts go signers-writable, signers-read-only,
    writable, read-only, with the fee payer first; that order is what the header counts."""
    metas: "OrderedDict[str, List[bool]]" = OrderedDict([(payer, [True, True])])
    for ix in instructions:
        for k in ix["keys"]:
            m = metas.setdefault(k["pubkey"], [False, False])
            m[0] = m[0] or bool(k.get("isSigner"))
            m[1] = m[1] or bool(k.get("isWritable"))
        metas.setdefault(ix["programId"], [False, False])
    keys = sorted(metas, key=lambda a: (not metas[a][0], not metas[a][1]))   # stable: payer stays first
    index = {a: i for i, a in enumerate(keys)}
    signed = [a for a in keys if metas[a][0]]
    header = bytes([len(signed), sum(1 for a in signed if not metas[a][1]),
                    sum(1 for a in keys if not metas[a][0] and not metas[a][1])])
    out = bytearray(header) + compact_u16(len(keys))
    for a in keys:
        out += b58decode(a).rjust(32, b"\0")
    out += b58decode(blockhash).rjust(32, b"\0")
    out += compact_u16(len(instructions))
    for ix in instructions:
        data = bytes(ix.get("data") or [])
        out.append(index[ix["programId"]])
        out += compact_u16(len(ix["keys"])) + bytes(index[k["pubkey"]] for k in ix["keys"])
        out += compact_u16(len(data)) + data
    return bytes(out)


# ---------------------------------------------------------------------- what may be signed
#
# The trading key signs what Phoenix's API builds, so a compromised or buggy API must not be
# able to slip in anything else, such as a System or Token transfer out of the trading wallet.
# Each transaction is checked before it is signed: the programs it calls, which Phoenix
# instructions those are, how many there are, and the priority fee it would pay.

#: Phoenix Eternal, mainnet. Source: Rise SDK, rust/ix/src/constants.rs (PROD_PHOENIX_PROGRAM_ID)
#: and ts/src/core/constants.ts, github.com/Ellipsis-Labs/rise-public.
PHOENIX_PROGRAM = "EtrnLzgbS7nMMy5fbD42kXiUzGg8XQzJ972Xtk1cjWih"
#: Solana's compute-budget program: sets the compute limit and the priority fee, nothing else.
COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111"
#: Not System, Token or Associated Token: Phoenix creates its own accounts from inside its
#: program, so a builder never needs them at the top level, and they are how money would leave.

MAX_CU_LIMIT = 1_400_000           # Solana's own maximum
MAX_CU_PRICE = 1_000_000           # micro-lamports per unit: at most 0.0014 SOL of priority fee

#: Phoenix instructions each action may contain (Rise SDK, rust/ix/src/discriminants.rs), and the
#: one it must. Isolated orders fund a child account from the cross one and sweep it back,
#: which is what the extra instructions are; a real mainnet isolated order carries exactly
#: realloc, sync, transfer, place_market_order and the two sweeps back.
_ORDER = {"realloc_trader", "register_trader", "sync_parent_to_child", "transfer_collateral",
          "place_market_order", "transfer_collateral_child_to_parent",
          "transfer_native_sol_from_child_to_parent", "transfer_spot_from_child_to_parent",
          "create_conditional_orders_account", "place_stop_loss", "place_position_conditional_order"}
_STOP = {"realloc_trader", "create_conditional_orders_account", "place_stop_loss",
         "place_position_conditional_order"}
ACTIONS = {  # action: (allowed, required one of, most instructions incl. compute budget)
    "entry": (_ORDER, {"place_market_order"}, 14),
    "close": (_ORDER, {"place_market_order"}, 14),
    "stop-loss": (_STOP, {"place_stop_loss", "place_position_conditional_order"}, 6),
    "cancel": ({"cancel_stop_loss", "cancel_conditional_order"},
               {"cancel_stop_loss", "cancel_conditional_order"}, 4),
}


def discriminator(name: str) -> bytes:
    """A Phoenix instruction's first 8 data bytes: sha256("global:<name>")[:8] (the Rise SDK's
    ``sha2_const``). Checked against a real mainnet isolated-order transaction."""
    import hashlib
    return hashlib.sha256(f"global:{name}".encode()).digest()[:8]


#: Never allowed; listed only so a refusal can name what it saw.
_NEVER = {"withdraw_funds", "withdraw_funds_with_fee", "withdraw_native_sol", "withdraw_spot",
          "withdraw_spot_with_fee", "withdraw_to_target_leverage", "deposit_funds", "delegate_trader",
          "transfer_native_sol", "transfer_spot", "create_escrow_request", "upsert_escrow_request",
          "close_trader_account", "place_market_order_delegated"}
_NAMES = {discriminator(n): n for n in _NEVER.union(*(a | r for a, r, _ in ACTIONS.values()))}


def vet(instructions: List[Dict], action: str) -> None:
    """Refuse, before anything is signed, a transaction that does more than ``action`` needs."""
    allowed, required, most = ACTIONS[action]
    if len(instructions) > most:
        raise AdapterError(f"refused to sign the {action}: Phoenix built {len(instructions)} "
                           f"instructions, more than the {most} it ever needs")
    seen = set()
    for ix in instructions:
        prog, data = ix.get("programId"), bytes(ix.get("data") or [])
        if prog == COMPUTE_BUDGET:
            if data[:1] == b"\x02" and len(data) == 5 and int.from_bytes(data[1:], "little") <= MAX_CU_LIMIT:
                continue
            if data[:1] == b"\x03" and len(data) == 9 and int.from_bytes(data[1:], "little") <= MAX_CU_PRICE:
                continue
            raise AdapterError(f"refused to sign the {action}: a compute-budget instruction asks "
                               f"for more than this adapter allows (priority fee or limit)")
        if prog != PHOENIX_PROGRAM:
            raise AdapterError(f"refused to sign the {action}: an instruction calls program "
                               f"{short(str(prog))}, which is not Phoenix. Nothing was sent")
        name = _NAMES.get(data[:8])
        if name is None or name not in allowed:
            raise AdapterError(f"refused to sign the {action}: it contains a Phoenix instruction "
                               f"({name or data[:8].hex()}) that {'an' if action[0] in 'aeiou' else 'a'} {action} "
                               f"never needs. Nothing was sent")
        seen.add(name)
    if not seen & required:
        raise AdapterError(f"refused to sign the {action}: it does not contain "
                           f"{' or '.join(sorted(required))}. Nothing was sent")


# ---------------------------------------------------------------------- units

def _dec(v) -> Decimal:
    return Decimal(str(v))


def to_ticks(price: float, m: Dict, up: bool = False) -> int:
    """USD price -> Phoenix ticks, as the Rise SDK's priceUsdToTicks does."""
    tick, d = _dec(m["tickSize"]), int(m["baseLotsDecimals"])
    num = _dec(price) * QUOTE_LOTS_PER_USD
    den = tick * (Decimal(10) ** d if d >= 0 else 1)
    if d < 0:
        num *= Decimal(10) ** -d
    return int((num / den).to_integral_value(ROUND_CEILING if up else ROUND_FLOOR))


def from_ticks(ticks: int, m: Dict) -> float:
    tick, d = _dec(m["tickSize"]), int(m["baseLotsDecimals"])
    return float(_dec(ticks) * tick * (Decimal(10) ** d) / QUOTE_LOTS_PER_USD)


def to_lots(qty: float, m: Dict) -> int:
    """Base units -> whole base lots, rounded down."""
    return int((_dec(qty) * Decimal(10) ** int(m["baseLotsDecimals"])).to_integral_value(ROUND_FLOOR))


def from_lots(lots, m: Dict) -> float:
    return float(_dec(lots) / Decimal(10) ** int(m["baseLotsDecimals"]))


def _amt(v) -> Optional[float]:
    """Phoenix sends money as {"value","decimals","ui"} objects, or as plain strings."""
    if isinstance(v, dict):
        if v.get("ui") is not None:
            return float(v["ui"])
        if v.get("value") is not None:
            return float(v["value"]) / 10 ** int(v.get("decimals") or 0)
        return None
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _ms(ts: str) -> Optional[int]:
    try:
        return int(datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                   .replace(tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError:
        return None


#: A stop-loss leg closes a long when price falls, a short when it rises; a take-profit the reverse.
def _direction(kind: str, close_side: str) -> str:
    falls = (kind == "sl") == (close_side == "ask")
    return "less_than" if falls else "greater_than"


_DONE = {"cancelled", "canceled", "triggered", "filled", "expired", "executed", "inactive"}


class Adapter(BaseAdapter):
    label = "Phoenix"

    def __init__(self, connection: Dict, secret: Dict[str, str]):
        super().__init__(connection, secret)
        self.authority = address((secret.get("api_key") or "").strip())
        if not (secret.get("secret") or "").strip():
            raise AdapterError("Phoenix needs the trading key: the secret key of the wallet you set "
                               "as this account's position authority")
        signer = Signer(*parse_key(secret["secret"]))
        self.trader = b58encode(signer.public)
        if self.trader == self.authority:
            raise AdapterError("that is your main wallet's key, which can withdraw. Make a separate "
                               "trading wallet, set it as this account's position authority, and use "
                               "its key here")
        self._signer = signer
        self.rpc_url = (secret.get("password") or DEFAULT_RPC).strip()
        if not self.rpc_url.startswith("https://"):
            raise AdapterError("the Solana RPC address must start with https://")
        self.secret = {"api_key": self.authority}   # the key lives in the signer, nowhere else
        self._markets: Dict[str, Tuple[float, Dict]] = {}
        self._sleep = time.sleep

    # ------------------------------------------------------------------ transport

    def _api(self, method: str, path: str, params: Optional[Dict] = None, body=None):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     method=method, headers={"Content-Type": "application/json",
                                                             "User-Agent": "opentradingagents/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            detail = (e.read() or b"").decode(errors="replace")[:300]
            raise AdapterError(f"Phoenix {path} failed ({e.code}): {detail}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise AdapterError(f"Phoenix {path} failed: {getattr(e, 'reason', e)}") from None

    def _rpc(self, method: str, params: List):
        """One Solana JSON-RPC call. The RPC address may hold an API key: never in an error."""
        req = urllib.request.Request(self.rpc_url, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "opentradingagents/0.1"},
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode())
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise AdapterError(f"Solana RPC {method} failed ({e.code})") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            why = str(getattr(e, "reason", e)).replace(self.rpc_url, "<rpc>")
            raise AdapterError(f"Solana RPC {method} failed: {why}") from None
        err = out.get("error")
        if err:
            if method == "sendTransaction":
                raise Refused(_why(err))
            raise AdapterError(f"Solana RPC {method}: {(err or {}).get('message', err)}")
        return out.get("result")

    def _send(self, path: str, body: Dict, what: str) -> Tuple[str, bool]:
        """Build with Phoenix, sign here, send through the RPC. Returns (signature, landed).

        ``landed`` False is certain: the transaction's blockhash expired without it, so it can
        never execute. When neither is known in time this raises instead of guessing."""
        ixs = self._api("POST", path, body=body)
        if not isinstance(ixs, list) or not ixs:
            raise AdapterError(f"Phoenix {path} built no instructions for this {what}")
        others = {k["pubkey"] for ix in ixs for k in ix.get("keys", []) if k.get("isSigner")} - {self.trader}
        if others:
            raise AdapterError(f"this {what} needs a signature from {', '.join(short(a) for a in sorted(others))}, "
                               f"not just the trading key, so it was not sent. Check that the trading "
                               f"wallet is this account's position authority")
        vet(ixs, what)
        bh =self._rpc("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]
        msg = compile_message(self.trader, ixs, bh["blockhash"])
        sig = self._signer.sign(msg)
        tx = compact_u16(1) + sig + msg
        if len(tx) > MAX_TX_BYTES:
            raise AdapterError(f"the {what} transaction is {len(tx)} bytes, over Solana's {MAX_TX_BYTES}")
        txid = b58encode(sig)
        try:
            self._rpc("sendTransaction", [base64.b64encode(tx).decode(),
                                          {"encoding": "base64", "preflightCommitment": "confirmed"}])
        except Refused:
            raise
        except AdapterError:
            pass   # a lost reply is not a lost transaction: the RPC may have forwarded it
        return txid, self._confirm(txid, int(bh["lastValidBlockHeight"]))

    def _confirm(self, txid: str, last_valid: int) -> bool:
        for _ in range(CONFIRM_POLLS):
            st = (self._rpc("getSignatureStatuses", [[txid]]) or {}).get("value", [None])[0]
            if st and st.get("err"):
                raise Refused(f"the transaction failed on chain: {st['err']}")
            if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
                return True
            if st is None and int(self._rpc("getBlockHeight", [{"commitment": "confirmed"}]) or 0) > last_valid:
                return False
            self._sleep(1.0)
        raise AdapterError(f"Solana did not confirm transaction {txid} in time, and it may still "
                           f"land. Check the position on phoenix.trade")

    def _settle(self, symbol: str, want_open: bool) -> Optional[Dict]:
        """Phoenix's account view trails the chain by a moment: wait for it to catch up."""
        for i in range(STATE_POLLS):
            f = self._find(symbol)
            if (f is not None) == want_open:
                return f
            if i < STATE_POLLS - 1:
                self._sleep(1.0)
        return f

    # ------------------------------------------------------------------ reads

    def _market(self, symbol: str) -> Dict:
        name = phoenix_symbol(symbol)
        at, m = self._markets.get(name, (0.0, None))
        if m is None or time.time() - at > 60:
            m = self._api("GET", f"/v1/view/exchange/market/{urllib.parse.quote(name)}")
            if not isinstance(m, dict) or "tickSize" not in m or "baseLotsDecimals" not in m:
                raise AdapterError(f"{symbol} is not a Phoenix market ({name})")
            self._markets[name] = (time.time(), m)
        return m

    def _state(self) -> List[Dict]:
        res = self._api("GET", f"/v1/trader/state/{self.authority}", {"traderPdaIndex": 0}) or {}
        snap = res.get("snapshot") or {}
        if (snap.get("capabilities") or {}).get("state") == "uninitialized" or not snap.get("subaccounts"):
            raise AdapterError(f"no Phoenix trader account for wallet {short(self.authority)}. Open "
                               f"phoenix.trade with that wallet and deposit first")
        return snap["subaccounts"]

    def _find(self, symbol: str, subs: Optional[List[Dict]] = None) -> Optional[Dict]:
        """This symbol's open position: the isolated one first, since that is what we open."""
        name = phoenix_symbol(symbol)
        found = []
        for sub in subs if subs is not None else self._state():
            for row in sub.get("positions") or []:
                if row.get("symbol") == name and float(row.get("basePositionLots") or 0) != 0:
                    found.append((int(sub.get("subaccountIndex") or 0) == 0, sub, row))
        if not found:
            return None
        _, sub, row = sorted(found, key=lambda f: f[0])[0]
        return {"sub": int(sub.get("subaccountIndex") or 0), "subaccount": sub, "row": row}

    def _legs(self, symbol: str, sub: Dict) -> List[Dict]:
        """Live stop-loss and take-profit legs on this symbol in one subaccount."""
        name, legs = phoenix_symbol(symbol), []
        rows = [r for r in sub.get("positions") or [] if r.get("symbol") == name]
        rows += [r for r in sub.get("triggers") or [] if r.get("symbol") == name]
        for r in rows:
            for field, kind, cond in (("stopLossTriggers", "sl", False), ("takeProfitTriggers", "tp", False),
                                      ("conditionalStopLossTriggers", "sl", True),
                                      ("conditionalTakeProfitTriggers", "tp", True)):
                for t in r.get(field) or []:
                    if str(t.get("status") or "active").lower() in _DONE:
                        continue
                    trig = t.get("trigger") or {}
                    ident = t.get("stopLossId") or t.get("takeProfitId") or t.get("conditionalStopLossId") \
                        or t.get("conditionalTakeProfitId")
                    close_side = str(trig.get("side") or "").lower()
                    legs.append({"kind": kind, "conditional": cond, "id": ident,
                                 "direction": _direction(kind, close_side) if close_side in ("bid", "ask")
                                 else None})
        return legs

    # ------------------------------------------------------------------ account

    def check(self) -> Dict:
        subs = self._state()
        lamports = (self._rpc("getBalance", [self.trader, {"commitment": "confirmed"}]) or {}).get("value") or 0
        if lamports / 1e9 < MIN_FEE_SOL:
            raise AdapterError(f"the trading wallet {short(self.trader)} needs at least {MIN_FEE_SOL} SOL "
                               f"to pay network fees; it has {lamports / 1e9:g}")
        return {"ok": True, "balance": self._equity(subs), "currency": "USDC",
                "account": f"wallet {short(self.authority)} · trading key {short(self.trader)}"}

    @staticmethod
    def _equity(subs: List[Dict]) -> float:
        total, seen = 0.0, False
        for sub in subs:
            v = _amt((sub.get("margin") or {}).get("portfolioValue"))
            if v is not None:
                total, seen = total + v, True
        if not seen:
            raise AdapterError("Phoenix could not value this account right now (margin unavailable)")
        return total

    def balance(self, symbol: str) -> float:
        return self._equity(self._state())

    def free_margin(self, symbol: str) -> float:
        """What the cross account can still move into a new isolated position."""
        cross = next((s for s in self._state() if int(s.get("subaccountIndex") or 0) == 0), {})
        mg = cross.get("margin") or {}
        free = _amt(mg.get("withdrawableQuoteCollateral"))
        if free is None:
            free = (_amt(mg.get("effectiveCollateral")) or 0.0) - (_amt(mg.get("initialMargin")) or 0.0)
        return max(free, 0.0)

    def market(self, symbol: str) -> Optional[Dict]:
        m = self._market(symbol)
        tiers = m.get("leverageTiers") or [{}]
        return {"base": m.get("symbol"), "quote": "USDC",
                "kind": KINDS.get(str((m.get("metadata") or {}).get("assetClass") or "").lower(), "perp"),
                "tick": from_ticks(1, m), "lot": from_lots(1, m),
                "max_leverage": tiers[0].get("maxLeverage")}

    def price(self, symbol: str) -> float:
        name = phoenix_symbol(symbol)
        res = self._api("GET", f"/v1/market/{urllib.parse.quote(name)}/mark-price") or {}
        px = _amt((res.get("markPrice") or {}).get("price"))
        if not px:
            raise AdapterError(f"Phoenix has no mark price for {name} right now")
        return px

    # ------------------------------------------------------------------ positions

    def position(self, symbol: str) -> Optional[Dict]:
        f = self._find(symbol)
        if f is None:
            return None
        m = self._market(symbol)
        lots = float(f["row"]["basePositionLots"])
        qty, entry = abs(from_lots(lots, m)), float(f["row"].get("entryPriceUsd") or 0.0)
        side = "long" if lots > 0 else "short"
        liq = _amt(((f["subaccount"].get("margin") or {}).get("positions") or {})
                   .get(phoenix_symbol(symbol), {}).get("liquidationPrice"))
        try:
            pnl = (self.price(symbol) - entry) * qty * (1 if side == "long" else -1)
        except AdapterError:
            pnl = 0.0
        return {"side": side, "qty": qty, "entry": entry, "liquidation": liq if liq and liq > 0 else None,
                "unrealized_pnl": pnl}

    def round_qty(self, symbol: str, qty: float) -> float:
        m = self._market(symbol)
        lots = to_lots(max(qty, 0.0), m)
        return from_lots(lots, m) if lots >= 1 else 0.0

    def _fills(self, symbol: str) -> List[Dict]:
        res = self._api("GET", f"/v1/trader/{self.authority}/trades-history",
                        {"pdaIndex": 0, "marketSymbol": phoenix_symbol(symbol), "limit": 100}) or {}
        return res.get("data") or []

    def exit_fills(self, symbol: str, side: str, since_ms: int) -> Optional[Dict]:
        """Fills that shrank a ``side`` position. ``baseLotsDelta`` is in base units here,
        whatever its name says (the trader-state rows are the ones counted in lots)."""
        qty = cost = fee = 0.0
        for r in self._fills(symbol):
            at, delta = _ms(r.get("timestamp")), _amt(r.get("baseLotsDelta")) or 0.0
            before = _amt(r.get("baseLotsBefore")) or 0.0
            if at is None or at < since_ms:
                continue
            closing = (before > 0 and delta < 0) if side == "long" else (before < 0 and delta > 0)
            if not closing:
                continue
            q = min(abs(delta), abs(before))
            qty += q
            cost += q * (_amt(r.get("price")) or 0.0)
            fee += _amt(r.get("fees")) or 0.0
        if qty <= 0:
            return None
        return {"price": cost / qty, "qty": qty, "fee": round(fee, 6)}

    # ------------------------------------------------------------------ orders

    def _who(self) -> Dict:
        return {"authority": self.authority, "positionAuthority": self.trader, "feePayer": self.trader}

    def open(self, symbol: str, side: str, qty: float, stop: float, target: Optional[float],
             leverage: float, margin_mode: str, max_slippage_pct: float = 0.2) -> Dict:
        m = self._market(symbol)
        if m.get("marketStatus", "active") != "active":
            raise AdapterError(f"{symbol} is not trading on Phoenix right now ({m.get('marketStatus')})")
        if self._find(symbol) is not None:
            raise AdapterError(f"there is already a Phoenix position in {phoenix_symbol(symbol)}; "
                               f"close it first so this one is not added to it")
        lots = to_lots(qty, m)
        if lots < 1:
            raise NoFillError(f"{qty} is less than one Phoenix lot of {phoenix_symbol(symbol)}")
        long = side == "long"
        mark = self.price(symbol)
        worst = mark * (1 + max_slippage_pct / 100) if long else mark * (1 - max_slippage_pct / 100)
        max_lev = float(((m.get("leverageTiers") or [{}])[0]).get("maxLeverage") or 1)
        lev = max(1.0, min(float(leverage), max_lev))
        notional = _dec(from_lots(lots, m)) * _dec(worst)
        fees = notional * _dec(m.get("takerFee") or 0.001) * 2
        transfer = int(((notional / _dec(lev)) * MARGIN_HEADROOM + fees) * QUOTE_LOTS_PER_USD) + 1
        tpsl = {"stopLossTriggerPrice": stop}
        if target is not None:
            tpsl["takeProfitTriggerPrice"] = target
        body = {**self._who(), "symbol": phoenix_symbol(symbol), "side": "bid" if long else "ask",
                "numBaseLots": lots, "maxPriceInTicks": to_ticks(worst, m, up=not long),
                "transferAmount": transfer, "tpSl": tpsl}
        # no targetLeverage: it adds WithdrawToTargetLeverage, which vet() does not let through;
        # the 10% headroom comes back to the cross account when the position closes
        txid, landed, why = None, False, ""
        try:
            txid, landed = self._send("/v1/ix/place-isolated-market-order", body, "entry")
        except Refused as e:
            why = f": {e}"
        # The account is what counts, never the reply: a slow account view must not turn a
        # live position into "nothing filled".
        f = self._settle(symbol, want_open=True) if landed else self._find(symbol)
        if f is None:
            if landed and any(r.get("signature") == txid for r in self._fills(symbol)):
                raise AdapterError(f"the entry filled (transaction {txid}) but Phoenix does not show "
                                   f"the position yet. Check it on phoenix.trade")
            raise NoFillError(f"nothing filled within {max_slippage_pct}% of {mark:g}{why}")
        pos = self.position(symbol)
        warnings = []
        if lev < float(leverage):
            warnings.append(f"leverage capped at {lev:g}x by Phoenix for {phoenix_symbol(symbol)}")
        if margin_mode != "isolated":
            warnings.append("Phoenix positions opened here are always isolated")
        if to_lots(pos["qty"], m) < lots:
            warnings.append(f"part fill: {pos['qty']:g} of {from_lots(lots, m):g}")
        legs = self._legs(symbol, f["subaccount"])
        if not any(leg["kind"] == "sl" for leg in legs):
            legs = self._place_stop(symbol, f, long, stop)
        if target is not None and not any(leg["kind"] == "tp" for leg in legs):
            warnings.append("take-profit not placed on Phoenix; the stop-loss is")
        sl = next(leg for leg in legs if leg["kind"] == "sl")
        tp = next((leg for leg in legs if leg["kind"] == "tp"), None)
        return {"order_id": txid or "phoenix-entry", "price": pos["entry"], "qty": pos["qty"],
                "stop_order_id": sl["id"] or f"phoenix-sl-{f['sub']}",
                "target_order_id": (tp["id"] or f"phoenix-tp-{f['sub']}") if tp else None,
                "warnings": warnings}

    def _place_stop(self, symbol: str, f: Dict, long: bool, stop: float) -> List[Dict]:
        """The entry carries its stop. If the stop is not on the account after all, place it
        alone; if that fails too, close the position: it must never stay open unprotected."""
        err = None
        try:
            self._send("/v1/ix/place-stop-loss-order", {
                **self._who(), "symbol": phoenix_symbol(symbol), "side": "bid" if long else "ask",
                "traderPdaIndex": 0, "traderSubaccountIndex": f["sub"], "isIsolated": f["sub"] > 0,
                "stopLossTriggerPrice": stop}, "stop-loss")
        except AdapterError as e:
            err = e
        for i in range(1 if err else STATE_POLLS):
            now = self._find(symbol)
            legs = self._legs(symbol, now["subaccount"]) if now else []
            if any(leg["kind"] == "sl" for leg in legs):
                return legs
            if i < STATE_POLLS - 1 and not err:
                self._sleep(1.0)
        why = f" ({err})" if err else ""
        try:
            self.close(symbol)
        except AdapterError as e:
            raise ProtectionError(f"Phoenix did not take the stop-loss{why}, and closing failed ({e}): "
                                  f"the position is OPEN WITHOUT A STOP. Close it on phoenix.trade") from None
        raise ProtectionError(f"Phoenix did not take the stop-loss{why}; the position was closed")

    def cleanup(self, symbol: str) -> int:
        """Cancel every stop-loss and take-profit leg on this symbol, in every subaccount.
        This adapter places no resting limit orders, and Phoenix's API has no builder to cancel
        them, so any you placed by hand on phoenix.trade stay."""
        n = 0
        for sub in self._state():
            idx = int(sub.get("subaccountIndex") or 0)
            where = {**self._who(), "symbol": phoenix_symbol(symbol), "traderPdaIndex": 0,
                     "traderSubaccountIndex": idx, "isIsolated": idx > 0}
            where.pop("feePayer")
            done = set()
            for leg in self._legs(symbol, sub):
                if leg["conditional"]:
                    try:
                        index = int(leg["id"])
                    except (TypeError, ValueError):
                        raise AdapterError(f"cannot cancel conditional order {leg['id']!r} on "
                                           f"{phoenix_symbol(symbol)}: no numeric index") from None
                    self._send("/v1/ix/cancel-conditional-order", {
                        **where, "executionDirection": leg["direction"] or "less_than",
                        "conditionalOrderIndex": index}, "cancel")
                    n += 1
                    continue
                # one stop-loss leg per direction; a leg that does not say its side gets both
                for d in [leg["direction"]] if leg["direction"] else ["less_than", "greater_than"]:
                    if d in done:
                        continue
                    try:
                        self._send("/v1/ix/cancel-stop-loss-order", {**where, "executionDirection": d}, "cancel")
                    except Refused:
                        if leg["direction"]:
                            raise
                        continue   # the guessed side held nothing
                    done.add(d)
                    n += 1
        return n

    def close(self, symbol: str) -> Dict:
        f = self._find(symbol)
        if f is None:
            self.cleanup(symbol)
            return {}
        m = self._market(symbol)
        lots = int(abs(float(f["row"]["basePositionLots"])))
        long = float(f["row"]["basePositionLots"]) > 0
        mark = self.price(symbol)
        worst = mark * (1 - CLOSE_SLIPPAGE_PCT / 100) if long else mark * (1 + CLOSE_SLIPPAGE_PCT / 100)
        body = {**self._who(), "symbol": phoenix_symbol(symbol), "side": "ask" if long else "bid",
                "numBaseLots": lots, "maxPriceInTicks": to_ticks(worst, m, up=long),
                "isReduceOnly": True}
        txid, landed = self._send("/v1/ix/place-isolated-market-order", body, "close")
        if not landed:
            raise AdapterError(f"the close of {phoenix_symbol(symbol)} expired before it reached Solana; "
                               f"the position is still open")
        if self._settle(symbol, want_open=False) is not None:
            # leave the stop in place: the engine keeps tracking a position that is still open
            raise AdapterError(f"the close of {phoenix_symbol(symbol)} did not fully fill; it is still open")
        self.cleanup(symbol)
        rows = [r for r in self._fills(symbol) if r.get("signature") == txid]
        q = sum(abs(_amt(r.get("baseLotsDelta")) or 0.0) for r in rows)
        price = sum(abs(_amt(r.get("baseLotsDelta")) or 0.0) * (_amt(r.get("price")) or 0.0) for r in rows) / q \
            if q else mark
        return {"order_id": txid, "price": price, "qty": from_lots(lots, m)}


def _why(err: Dict) -> str:
    """The useful part of a refused send: the message and the program's own last word."""
    msg = str((err or {}).get("message") or err)
    logs = ((err or {}).get("data") or {}).get("logs") or []
    last = next((ln for ln in reversed(logs) if "rror" in ln or "failed" in ln), None)
    return f"{msg} ({last})" if last else msg
