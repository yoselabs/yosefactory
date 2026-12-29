Fix (conductor): fetch.py raises internal _TransportFailure inside breaker for timeout/dns/proxy/connection errors; caller still gets the verdict even if breaker suppresses. 45 passed.
