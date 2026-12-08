import pytest

from parsemaxxing.environments.net import UnsafeUrl, check_url


def resolver(answers):
    return lambda host, port: answers[host]


GOOD = resolver({"sh1.example.com": ["10.1.2.3"], "sh2.example.com": ["2001:db8::5"]})


def test_normalises_and_defaults_port():
    assert check_url("https://SH1.example.com", GOOD) == "https://sh1.example.com:8089"
    assert check_url("https://sh1.example.com:8090/", GOOD) == "https://sh1.example.com:8090"
    assert check_url("https://sh2.example.com", GOOD) == "https://sh2.example.com:8089"
    assert check_url("https://[2001:db8::7]:8089", GOOD) == "https://[2001:db8::7]:8089"
    assert check_url("https://192.168.1.10:8089", GOOD) == "https://192.168.1.10:8089"  # private ok


@pytest.mark.parametrize(
    "url",
    [
        "http://sh1.example.com:8089",  # plain http
        "https://admin:pw@sh1.example.com:8089",  # userinfo
        "https://user@sh1.example.com",  # userinfo without password
        "https://127.0.0.1:8089",  # loopback
        "https://127.8.9.1",
        "https://[::1]:8089",
        "https://169.254.169.254",  # cloud metadata
        "https://[fe80::1]:8089",  # IPv6 link-local
        "https://[fe80::1%25eth0]:8089",  # with a zone id
        "https://[::ffff:127.0.0.1]",  # IPv4-mapped loopback
        "https://[::ffff:169.254.169.254]",
        "https://0.0.0.0:8089",  # unspecified
        "https://0.1.2.3",  # 0/8
        "https://[::]:8089",
        "https://224.0.0.1",  # multicast
        "https://240.0.0.1",  # reserved
        "https://2130706433:8089",  # decimal-encoded 127.0.0.1
        "https://0x7f000001",  # hex-encoded
        "https://0177.0.0.1",  # octal
        "https://127.1",  # short form
        "https://sh1.example.com:8089/services",  # path
        "https://sh1.example.com:8089?x=1",  # query
        "https://sh1.example.com:8089#f",  # fragment
        "https://sh1.example.com:0",
        "https://sh1.example.com:99999",
        "ftp://sh1.example.com",
        "",
        "https://",
        "https://sh_1.example.com",
    ],
)
def test_refused(url):
    with pytest.raises(UnsafeUrl):
        check_url(url, GOOD)


def test_name_resolving_to_unsafe_address_is_refused():
    bad = resolver({"meta.example.com": ["10.0.0.1", "169.254.169.254"]})
    with pytest.raises(UnsafeUrl):
        check_url("https://meta.example.com", bad)
    with pytest.raises(UnsafeUrl):
        check_url("https://lo.example.com", resolver({"lo.example.com": ["127.0.0.1"]}))


def test_unresolvable_name():
    def fail(host, port):
        raise OSError("nope")

    with pytest.raises(UnsafeUrl, match="does not resolve"):
        check_url("https://gone.example.com", fail)
    with pytest.raises(UnsafeUrl, match="does not resolve"):
        check_url("https://gone.example.com", lambda h, p: [])


# --- appsec P17-L1: metadata and special-purpose ranges, embedded IPv4 ---


@pytest.mark.parametrize(
    "ip",
    [
        "fd00:ec2::254",  # AWS IPv6 metadata
        "100.100.100.200",  # Alibaba metadata
        "192.0.0.1",
        "198.18.0.1",
        "198.19.255.254",
        "2002:7f00:1::",  # 6to4 of 127.0.0.1
        "2002:a9fe:a9fe::",  # 6to4 of 169.254.169.254
        "2001:0:4136:e378:8000:63bf:80ff:fffe",  # Teredo, client 127.0.0.1
    ],
)
def test_special_ranges_refused(ip):
    from parsemaxxing.environments.net import check_address

    with pytest.raises(UnsafeUrl):
        check_address(ip)
    with pytest.raises(UnsafeUrl):
        check_url("https://x.example.com", resolver({"x.example.com": [ip]}))


def test_6to4_of_a_private_address_is_allowed():
    from parsemaxxing.environments.net import check_address

    assert check_address("2002:a01:203::") == "2002:a01:203::"  # 10.1.2.3
