import json
import logging
import socketserver
import sys
import threading
import time
from wsgiref.simple_server import WSGIServer, make_server
from bottle import Bottle, ServerAdapter, request, response, run
import MetaTrader5 as mt5

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger('mt5_server')

app = Bottle()

_MT5_LOCK = threading.RLock()
_ACCOUNTS_CACHE = {}
_ACCOUNTS_CACHE_TIME = {}


class _ThreadedWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class ThreadedWSGIRefServer(ServerAdapter):
    def run(self, handler):
        srv = make_server(self.host, self.port, handler, server_class=_ThreadedWSGIServer)
        srv.serve_forever()


def _cache_current_account(acc=None):
    if acc is None:
        acc = mt5.account_info()
    if acc is not None:
        acc_d = acc._asdict()
        _ACCOUNTS_CACHE[int(acc.login)] = acc_d
        _ACCOUNTS_CACHE_TIME[int(acc.login)] = time.time()
        return acc_d
    return None


def get_cached_account(account_target, max_age_sec=300, allow_switch=True):
    now = time.time()
    cfg = get_account_cfg(account_target)
    if not cfg:
        return None, False
    login = int(cfg['login'])

    with _MT5_LOCK:
        curr = mt5.account_info()
        if curr is not None:
            _cache_current_account(curr)
            if curr.login == login:
                return _ACCOUNTS_CACHE[login], False

        if login in _ACCOUNTS_CACHE and (now - _ACCOUNTS_CACHE_TIME.get(login, 0)) < max_age_sec:
            return _ACCOUNTS_CACHE[login], False

        if not allow_switch and login in _ACCOUNTS_CACHE:
            return _ACCOUNTS_CACHE[login], False

        if allow_switch and ensure_account(account_target):
            acc_d = _cache_current_account()
            if acc_d is not None:
                return acc_d, True
        return _ACCOUNTS_CACHE.get(login), False


def get_brokers_cfg():
    try:
        with open('Z:/root/AlgrokQuant/config/brokers.json') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f'Could not load brokers.json: {e}')
        return {}


def get_account_cfg(account_target=None):
    brokers = get_brokers_cfg()
    if not account_target:
        return brokers.get('icmarkets_mt5')
    tgt = str(account_target).strip().upper()
    if tgt in ['53138338', 'CAPITAL_PROPIO', 'RETAIL', '1000', 'CAPITAL_PROPIO_1K']:
        return brokers.get('icmarkets_mt5')
    if tgt in ['53138341', 'CFD_50K', 'PROP_FIRM_CFD', 'CFD', 'PROP_CFD']:
        return brokers.get('icmarkets_mt5_cfd_50k')
    if tgt in ['53138343', 'PROP_FIRM', 'FUTURES', 'PROP', '50000', '50K', 'PROP_FIRM_FUTURES', 'PROP_FUTURES']:
        return brokers.get('icmarkets_mt5_futures_50k')
    if tgt in ['53149480', 'LIBRO_A', 'LIBRO_A_500K', '500000', '500K']:
        return brokers.get('icmarkets_mt5_libro_a_500k')
    return brokers.get('icmarkets_mt5')


def ensure_connected():
    if mt5.terminal_info() is None or not mt5.terminal_info().connected:
        cfg = get_account_cfg('CAPITAL_PROPIO')
        logger.info('Initializing MT5 connection...')
        mt5.initialize(
            path='C:/ICMarketsMT5/terminal64.exe',
            login=int(cfg['login']),
            password=cfg['password'],
            server=cfg.get('server', 'ICMarketsSC-Demo'),
            portable=True
        )
        mt5.login(int(cfg['login']), password=cfg['password'], server=cfg.get('server', 'ICMarketsSC-Demo'))


def ensure_account(account_target=None):
    with _MT5_LOCK:
        ensure_connected()
        if not account_target:
            return True
        cfg = get_account_cfg(account_target)
        if not cfg:
            return False
        target_login = int(cfg['login'])
        curr = mt5.account_info()
        if curr is not None:
            _cache_current_account(curr)
            if curr.login == target_login:
                return True
        logger.info(f"Switching MT5 active login to {target_login} ({cfg.get('desk', '')})...")
        res = mt5.login(target_login, password=cfg['password'], server=cfg.get('server', 'ICMarketsSC-Demo'))
        if not res:
            err = mt5.last_error()
            logger.error(f"Failed switching to {target_login}: {err}")
            return False
        _cache_current_account()
        logger.info(f"Switched active login to {target_login} OK")
        return True


@app.hook('before_request')
def setup_cors():
    response.content_type = 'application/json'


@app.route('/health', method='GET')
def health():
    try:
        with _MT5_LOCK:
            ensure_connected()
            acc = mt5.account_info()
            if acc is None:
                return {'status': 'error', 'message': 'Account not loaded', 'error': mt5.last_error()}
            _cache_current_account(acc)
            return {
                'status': 'ok',
                'login': acc.login,
                'server': acc.server,
                'name': acc.name,
                'balance': acc.balance,
                'equity': acc.equity,
                'currency': acc.currency,
                'leverage': acc.leverage,
                'trade_allowed': acc.trade_allowed
            }
    except Exception as e:
        logger.exception('Health check failed')
        return {'status': 'error', 'message': str(e)}


@app.route('/login', method='POST')
def switch_account():
    data = request.json or {}
    login = int(data.get('login'))
    password = str(data.get('password'))
    server = str(data.get('server', 'ICMarketsSC-Demo'))
    with _MT5_LOCK:
        ensure_connected()
        curr = mt5.account_info()
        if curr is not None and int(curr.login) == login:
            acc_d = _cache_current_account(curr)
            return {'status': 'ok', 'account': acc_d}
        logger.info(f'Switching MT5 login to {login} on {server}...')
        res = mt5.login(login, password=password, server=server)
        if not res:
            err = mt5.last_error()
            logger.error(f'Login to {login} failed: {err}')
            return {'status': 'error', 'error': err}
        acc_d = _cache_current_account()
        logger.info(f'Switched successfully to {login}! Balance: {acc_d.get("balance") if acc_d else None}')
        return {'status': 'ok', 'account': acc_d}


@app.route('/account', method='GET')
def get_account():
    target = request.query.get('account') or request.query.get('branch')
    try:
        max_age = int(request.query.get('max_age', 0) or 0)
    except Exception:
        max_age = 0
    with _MT5_LOCK:
        ensure_connected()
        if target and max_age > 0:
            acc_d, _ = get_cached_account(target, max_age_sec=max_age, allow_switch=True)
            if acc_d is not None:
                return {'status': 'ok', 'cached': True, 'account': acc_d}
            return {'status': 'error', 'error': mt5.last_error()}
        if target:
            ok = ensure_account(target)
            if not ok:
                cfg = get_account_cfg(target)
                if cfg and int(cfg['login']) in _ACCOUNTS_CACHE:
                    return {'status': 'ok', 'cached': True, 'account': _ACCOUNTS_CACHE[int(cfg['login'])]}
                return {'status': 'error', 'error': mt5.last_error()}
        acc_d = _cache_current_account()
        if acc_d is None:
            cfg = get_account_cfg(target) if target else None
            if cfg and int(cfg['login']) in _ACCOUNTS_CACHE:
                return {'status': 'ok', 'cached': True, 'account': _ACCOUNTS_CACHE[int(cfg['login'])]}
            return {'status': 'error', 'error': mt5.last_error()}
        return {'status': 'ok', 'account': acc_d}


@app.route('/accounts_summary', method='GET')
def get_accounts_summary():
    with _MT5_LOCK:
        ensure_connected()
        force_refresh = request.query.get('refresh', '').lower() in ['1', 'true']
        max_age = 0 if force_refresh else 300
        keys = [
            ('capital_propio', 'CAPITAL_PROPIO'),
            ('prop_firm_cfd', 'PROP_FIRM_CFD'),
            ('prop_firm_futures', 'PROP_FIRM_FUTURES'),
            ('libro_a_500k', 'LIBRO_A_500K'),
        ]
        summary = {'status': 'ok'}
        switched_once = False
        for out_key, tgt_key in keys:
            try:
                allow_sw = force_refresh or (not switched_once)
                acc_data, did_switch = get_cached_account(tgt_key, max_age_sec=max_age, allow_switch=allow_sw)
                if did_switch:
                    switched_once = True
                summary[out_key] = acc_data
            except Exception as e:
                logger.warning(f"accounts_summary error for {tgt_key}: {e}")
                cfg = get_account_cfg(tgt_key)
                login = int(cfg['login']) if cfg else None
                summary[out_key] = _ACCOUNTS_CACHE.get(login)
        summary['prop_firm'] = summary.get('prop_firm_cfd') or summary.get('prop_firm_futures')
        curr = mt5.account_info()
        summary['current_login'] = curr.login if curr else None
        return summary


@app.route('/symbol_info', method='GET')
def get_symbol_info():
    sym = request.query.get('symbol')
    if not sym:
        return {'status': 'error', 'message': 'symbol required'}
    with _MT5_LOCK:
        ensure_connected()
        mt5.symbol_select(sym, True)
        info = mt5.symbol_info(sym)
        if info is None:
            return {'status': 'error', 'message': f'Symbol {sym} not found', 'error': mt5.last_error()}
        return {'status': 'ok', 'symbol': info._asdict()}


@app.route('/tick', method='GET')
def get_tick():
    sym = request.query.get('symbol')
    if not sym:
        return {'status': 'error', 'message': 'symbol required'}
    with _MT5_LOCK:
        ensure_connected()
        tick = mt5.symbol_info_tick(sym)
        if tick is None:
            return {'status': 'error', 'message': f'Tick for {sym} not found', 'error': mt5.last_error()}
        return {'status': 'ok', 'tick': tick._asdict()}


@app.route('/rates', method='GET')
def get_rates():
    sym = request.query.get('symbol')
    if not sym:
        return {'status': 'error', 'message': 'symbol required'}
    tf_str = str(request.query.get('timeframe', '1h') or '1h').strip().lower()
    try:
        count = max(1, min(5000, int(request.query.get('count', 500) or 500)))
    except Exception:
        count = 500
    tf_map = {
        '5m': mt5.TIMEFRAME_M5,
        '15m': mt5.TIMEFRAME_M15,
        '30m': mt5.TIMEFRAME_M30,
        '1h': mt5.TIMEFRAME_H1,
        '2h': mt5.TIMEFRAME_H2,
        '3h': mt5.TIMEFRAME_H3,
        '4h': mt5.TIMEFRAME_H4,
        '12h': mt5.TIMEFRAME_H12,
        '1d': mt5.TIMEFRAME_D1,
    }
    tf_const = tf_map.get(tf_str, mt5.TIMEFRAME_H1)
    with _MT5_LOCK:
        ensure_connected()
        mt5.symbol_select(sym, True)
        rates = mt5.copy_rates_from_pos(sym, tf_const, 0, count)
        if rates is None or len(rates) == 0:
            return {'status': 'error', 'message': f'No rates for {sym} {tf_str}', 'error': mt5.last_error(), 'bars': []}
        bars = [
            {
                't': int(r['time']),
                'o': float(r['open']),
                'h': float(r['high']),
                'l': float(r['low']),
                'c': float(r['close']),
                'v': float(r['tick_volume']),
            }
            for r in rates
        ]
        return {'status': 'ok', 'symbol': sym, 'timeframe': tf_str, 'bars': bars}


@app.route('/positions', method='GET')
def get_positions():
    target = request.query.get('account') or request.query.get('branch')
    sym = request.query.get('symbol')
    with _MT5_LOCK:
        ensure_connected()
        if target:
            if not ensure_account(target):
                return {'status': 'error', 'message': f'Failed switching to account {target}', 'positions': []}
        positions = mt5.positions_get(symbol=sym) if sym else mt5.positions_get()
        if positions is None:
            return {'status': 'ok', 'positions': []}
        return {'status': 'ok', 'positions': [p._asdict() for p in positions]}


@app.route('/orders', method='GET')
def get_orders():
    target = request.query.get('account') or request.query.get('branch')
    sym = request.query.get('symbol')
    with _MT5_LOCK:
        ensure_connected()
        if target:
            if not ensure_account(target):
                return {'status': 'error', 'message': f'Failed switching to account {target}', 'orders': []}
        orders = mt5.orders_get(symbol=sym) if sym else mt5.orders_get()
        if orders is None:
            return {'status': 'ok', 'orders': []}
        return {'status': 'ok', 'orders': [o._asdict() for o in orders]}


def resolve_filling_type(sym_name):
    info = mt5.symbol_info(sym_name)
    if info is None:
        return mt5.ORDER_FILLING_IOC
    modes = info.filling_mode
    if modes & 1:
        return mt5.ORDER_FILLING_FOK
    elif modes & 2:
        return mt5.ORDER_FILLING_IOC
    return mt5.ORDER_FILLING_RETURN


@app.route('/order', method='POST')
def send_order():
    data = request.json or {}
    target = data.get('account') or data.get('branch')
    sym = data.get('symbol')
    if not sym:
        return {'status': 'error', 'message': 'symbol required'}

    with _MT5_LOCK:
        ensure_connected()
        if target:
            if not ensure_account(target):
                return {'status': 'error', 'message': f'Failed switching to target account: {target}'}

        mt5.symbol_select(sym, True)
        tick = mt5.symbol_info_tick(sym)
        if not tick:
            return {'status': 'error', 'message': f'Could not get tick for {sym}'}

        order_type_str = data.get('type', 'BUY').upper()
        if order_type_str == 'BUY':
            order_type = mt5.ORDER_TYPE_BUY
            price = tick.ask if 'price' not in data else float(data['price'])
        elif order_type_str == 'SELL':
            order_type = mt5.ORDER_TYPE_SELL
            price = tick.bid if 'price' not in data else float(data['price'])
        else:
            return {'status': 'error', 'message': f'Unsupported order type: {order_type_str}'}

        volume = float(data.get('volume', 0.01))
        sl = float(data.get('sl', 0.0))
        tp = float(data.get('tp', 0.0))
        deviation = int(data.get('deviation', 20))
        magic = int(data.get('magic', 20261028))
        comment = str(data.get('comment', 'AlgrokQuant MT5'))

        filling = data.get('type_filling')
        if filling is None:
            filling = resolve_filling_type(sym)

        req = {
            'action': mt5.TRADE_ACTION_DEAL,
            'symbol': sym,
            'volume': volume,
            'type': order_type,
            'price': price,
            'sl': sl,
            'tp': tp,
            'deviation': deviation,
            'magic': magic,
            'comment': comment,
            'type_time': mt5.ORDER_TIME_GTC,
            'type_filling': filling
        }

        logger.info(f'Sending order request: {req}')
        res = mt5.order_send(req)
        if res is None:
            return {'status': 'error', 'message': 'order_send returned None', 'error': mt5.last_error()}

        res_dict = res._asdict()
        if res.retcode != mt5.TRADE_RETCODE_DONE:
            return {'status': 'failed', 'retcode': res.retcode, 'comment': res.comment, 'result': res_dict}

        return {'status': 'ok', 'retcode': res.retcode, 'order': res.order, 'deal': res.deal, 'result': res_dict}


@app.route('/close', method='POST')
def close_position():
    data = request.json or {}
    target = data.get('account') or data.get('branch')
    ticket = data.get('ticket')
    if not ticket:
        return {'status': 'error', 'message': 'ticket required'}

    with _MT5_LOCK:
        ensure_connected()
        if target:
            if not ensure_account(target):
                return {'status': 'error', 'message': f'Failed switching to target account: {target}'}

        positions = mt5.positions_get(ticket=int(ticket))
        if not positions:
            return {'status': 'error', 'message': f'Position {ticket} not found'}
        pos = positions[0]

        sym = pos.symbol
        tick = mt5.symbol_info_tick(sym)
        if not tick:
            return {'status': 'error', 'message': f'Could not get tick for {sym}'}

        if pos.type == mt5.ORDER_TYPE_BUY:
            close_type = mt5.ORDER_TYPE_SELL
            price = tick.bid
        else:
            close_type = mt5.ORDER_TYPE_BUY
            price = tick.ask

        volume = float(data.get('volume', pos.volume))
        deviation = int(data.get('deviation', 20))
        filling = data.get('type_filling')
        if filling is None:
            filling = resolve_filling_type(sym)

        req = {
            'action': mt5.TRADE_ACTION_DEAL,
            'symbol': sym,
            'volume': volume,
            'type': close_type,
            'position': pos.ticket,
            'price': price,
            'deviation': deviation,
            'magic': pos.magic,
            'comment': 'AlgrokQuant Close',
            'type_time': mt5.ORDER_TIME_GTC,
            'type_filling': filling
        }

        res = mt5.order_send(req)
        if res is None:
            return {'status': 'error', 'message': 'order_send returned None', 'error': mt5.last_error()}
        res_dict = res._asdict()
        if res.retcode != mt5.TRADE_RETCODE_DONE:
            return {'status': 'failed', 'retcode': res.retcode, 'comment': res.comment, 'result': res_dict}
        return {'status': 'ok', 'retcode': res.retcode, 'order': res.order, 'deal': res.deal, 'result': res_dict}


@app.route('/position_history', method='GET')
def get_position_history():
    target = request.query.get('account') or request.query.get('branch')
    pos_id = request.query.get('position_id')
    if not pos_id:
        return {'status': 'error', 'message': 'position_id required'}
    with _MT5_LOCK:
        ensure_connected()
        if target:
            if not ensure_account(target):
                return {'status': 'error', 'message': f'Failed switching to account {target}', 'deals': []}
        deals = mt5.history_deals_get(position=int(pos_id))
        if deals is None:
            return {'status': 'ok', 'deals': []}
        return {'status': 'ok', 'deals': [d._asdict() for d in deals]}


if __name__ == '__main__':
    logger.info('Initializing MT5 connection on startup...')
    with _MT5_LOCK:
        ensure_connected()
        acc = mt5.account_info()
        if acc:
            logger.info(f'MT5 initialized successfully! Account: {acc.login}, Balance: {acc.balance} {acc.currency}')
        else:
            logger.warning(f'MT5 initialization warning: {mt5.last_error()}')
        logger.info('Pre-warming accounts cache (all 4 desks)...')
        for warm_tgt in ['CAPITAL_PROPIO', 'PROP_FIRM_CFD', 'PROP_FIRM_FUTURES', 'LIBRO_A_500K']:
            try:
                acc_d, _ = get_cached_account(warm_tgt, max_age_sec=0, allow_switch=True)
                if acc_d:
                    logger.info(f"  Pre-warmed {warm_tgt} (#{acc_d.get('login')}): balance={acc_d.get('balance')}, equity={acc_d.get('equity')}")
            except Exception as e:
                logger.warning(f"  Pre-warm {warm_tgt} error: {e}")
    run(app, server=ThreadedWSGIRefServer, host='127.0.0.1', port=8001, quiet=False)
