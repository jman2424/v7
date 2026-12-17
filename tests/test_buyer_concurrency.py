"""Compare local server turns only. No speech recognition, audio or real HTTP providers."""
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from time import perf_counter
from xml.etree import ElementTree as ET

from tests.test_business_channel_providers import configured as _configured, phone
from tests.test_whatsapp_buyer_journey import buyer as _buyer

configured = _configured
buyer = _buyer


def test_mixed_customer_turns(app, configured, buyer):
    def timed(fn, *args):
        before = perf_counter()
        result = fn(*args)
        return round((perf_counter()-before)*1000), result

    def call(path, sid):
        result = phone(app.test_client(), app, path, CallSid=sid, SpeechResult='How much per month?', Confidence='0.96')
        assert result.status_code == 200
        return result.text

    def widget():
        result = app.test_client().post('/chat_api', json={'tenant':'EXAMPLE','message':'monthly subscriptions'})
        assert result.status_code == 200
        return result.json['reply']

    times = {'phone':[], 'widget':[], 'whatsapp':[]}
    answers = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(5):
            calls = []
            for j in range(2):
                sid = f'CA{2*i+j:032x}'
                prompt = phone(app.test_client(), app, CallSid=sid)
                path = ET.fromstring(prompt.data).find('Gather').get('action')
                calls.append((path, sid))
            jobs = [('phone', pool.submit(timed, call, *args)) for args in calls]
            jobs.extend([('widget',pool.submit(timed, widget)),
                         ('whatsapp',pool.submit(timed, buyer, 'monthly subscriptions'))])
            for channel, future in jobs:
                duration, text = future.result()
                times[channel].append(duration)
                answers.append((channel, text))
    print('mixed median/max ms', {k:(median(v), max(v)) for k,v in times.items()})
    for channel, answer in answers:
        assert 'Starter' in answer and '199' in answer, channel
