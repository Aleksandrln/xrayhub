package main

import (
	"net/netip"
	"testing"
)

const (
	tg   = `C:\Apps\Telegram.exe`
	game = `D:\Games\Dota\bin\dota2.exe`
	curl = `C:\Windows\System32\curl.exe`
)

func mustRules(t *testing.T, rules ...ruleSpec) *ruleSet {
	t.Helper()
	s, err := compileRules(rules, []string{"xray.exe", `C:\hub\router.exe`}, target{Action: actionBlock})
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func appRule(id string, children bool, apps ...string) ruleSpec {
	return ruleSpec{ID: id, Apps: apps, Children: children, target: target{Action: actionDirect}}
}

func TestDecideByProgram(t *testing.T) {
	s := mustRules(t,
		appRule("tree", true, "telegram.EXE"),
		appRule("alone", false, `c:/apps/alone.exe`),
		appRule("games", false, `D:\Games\`),
		appRule("dota", true, `D:\Games\Dota\`),
		appRule("one", false, `D:\Games\Dota\launcher.exe`))
	for _, c := range []struct {
		name, rule, reason string
		chain              []string
	}{
		{"имя без учёта регистра", "tree", reasonExe, []string{tg}},
		{"потомок", "tree", reasonChild, []string{curl, `C:\Windows\cmd.exe`, tg}},
		{"тот же exe без предка", "others", reasonOthers, []string{curl, `C:\Windows\explorer.exe`}},
		{"путь с другими разделителями", "alone", reasonExe, []string{`C:\Apps\Alone.exe`}},
		{"потомок правила без children", "others", reasonOthers, []string{curl, `C:\Apps\Alone.exe`, tg}},
		{"вложенная папка важнее", "dota", reasonFolder, []string{game}},
		{"внешняя папка", "games", reasonFolder, []string{`D:\Games\x.exe`}},
		{"exe важнее папки", "one", reasonExe, []string{`D:\Games\Dota\launcher.exe`}},
		{"похожее имя папки", "others", reasonOthers, []string{`D:\Games2\x.exe`}},
		{"потомок программы из папки", "dota", reasonChild, []string{curl, game}},
		{"своё правило важнее предка", "tree", reasonExe, []string{tg, game}},
		{"ядро по имени", "", reasonProtect, []string{`E:\bin\xray.exe`, tg}},
		{"ядро по пути", "", reasonProtect, []string{`C:\hub\router.exe`}},
		{"программа не найдена", "others", reasonOthers, nil},
		{"путь неизвестен", "tree", reasonChild, []string{"", tg}},
	} {
		if v := s.decide(c.chain, "", netip.AddrPort{}); v.Rule != c.rule || v.Reason != c.reason {
			t.Errorf("%s: %+v", c.name, v)
		}
	}
}

// Правило с Override важнее правил потомков, кроме таких же: из нескольких решает ближайшее.
func TestOverride(t *testing.T) {
	const term, cmd, shell = `C:\Apps\term.exe`, `C:\Windows\cmd.exe`, `C:\Windows\explorer.exe`
	override := func(id, app string, children bool) ruleSpec {
		r := appRule(id, children, app)
		r.Override = true
		return r
	}
	site := ruleSpec{ID: "site", Ports: []string{"53"}, target: target{Action: actionDirect}}
	own, plainCmd := appRule("curl", false, curl), appRule("cmd", false, cmd)
	strong := override("term", term, true)
	for _, c := range []struct {
		name, rule, reason string
		rules              []ruleSpec
		chain              []string
	}{
		{"важнее своего правила", "term", reasonChild, []ruleSpec{own, strong}, []string{curl, term}},
		{"через программу без правила", "term", reasonChild, []ruleSpec{own, strong}, []string{curl, cmd, term}},
		{"через правило без children", "term", reasonChild, []ruleSpec{plainCmd, strong}, []string{curl, cmd, term}},
		{"тот же exe без предка", "curl", reasonExe, []ruleSpec{own, strong}, []string{curl, shell}},
		{"без children не действует", "curl", reasonExe, []ruleSpec{own, override("term", term, false)},
			[]string{curl, term}},
		{"дальний предок без override", "curl", reasonExe, []ruleSpec{own, strong, appRule("shell", true, shell)},
			[]string{curl, shell}},
		{"ближний без override", "others", reasonOthers, []ruleSpec{plainCmd, strong, appRule("shell", true, shell)},
			[]string{curl, cmd, shell}},
		{"из двух — ближний", "term", reasonChild, []ruleSpec{own, strong, override("shell", shell, true)},
			[]string{curl, term, shell}},
		{"своё с override важнее предка", "term", reasonExe, []ruleSpec{strong, override("shell", shell, true)},
			[]string{term, shell}},
		{"предок — та же программа", "term", reasonExe, []ruleSpec{strong}, []string{term, term}},
		{"ядро", "", reasonProtect, []ruleSpec{strong}, []string{"xray.exe", term}},
		{"правило адреса", "site", reasonSite, []ruleSpec{strong, site}, []string{curl, term}},
	} {
		dst := netip.MustParseAddrPort("1.1.1.1:53")
		if v := mustRules(t, c.rules...).decide(c.chain, "", dst); v.Rule != c.rule || v.Reason != c.reason {
			t.Errorf("%s: %+v", c.name, v)
		}
	}
}

// final — ждать ли ещё неизвестных предков.
func TestRouteIsFinal(t *testing.T) {
	tree := appRule("tree", true, tg)
	site := ruleSpec{ID: "site", Ports: []string{"53"}, target: target{Action: actionDirect}}
	strong := tree
	strong.Override = true
	for _, c := range []struct {
		name  string
		rules []ruleSpec
		chain []string
		port  uint16
		final bool
	}{
		{"правила нет, но предок может решить", []ruleSpec{tree}, []string{curl}, 443, false},
		{"правил для потомков нет", []ruleSpec{appRule("alone", false, tg)}, []string{curl}, 443, true},
		{"своё правило", []ruleSpec{tree, appRule("own", false, curl)}, []string{curl}, 443, true},
		{"своё правило, но предок может быть важнее", []ruleSpec{strong, appRule("own", false, curl)}, []string{curl},
			443, false},
		{"своё правило с override", []ruleSpec{strong}, []string{tg}, 443, true},
		{"решил предок с override", []ruleSpec{strong, appRule("own", false, curl)}, []string{curl, tg}, 443, true},
		{"решил предок", []ruleSpec{tree}, []string{curl, tg}, 443, true},
		{"правило адреса", []ruleSpec{tree, site}, []string{curl}, 53, true},
		{"ядро", []ruleSpec{tree}, []string{"xray.exe"}, 443, true},
	} {
		dst := netip.AddrPortFrom(netip.MustParseAddr("1.1.1.1"), c.port)
		if _, final := mustRules(t, c.rules...).route(c.chain, "", dst); final != c.final {
			t.Errorf("%s: %v", c.name, final)
		}
	}
}

func TestDecideByAddress(t *testing.T) {
	site := func(id string, d, c, p []string) ruleSpec {
		return ruleSpec{ID: id, Domains: d, CIDRs: c, Ports: p, target: target{Action: actionGroup, Group: "g"}}
	}
	s := mustRules(t, appRule("app", true, tg),
		site("sub", []string{".only.sub"}, nil, nil),
		site("domain", []string{"example.com"}, nil, []string{"443", "8000:9000"}),
		site("net", nil, []string{"10.0.0.0/8", "1.1.1.1"}, nil),
		site("low", nil, nil, []string{":80"}))
	for _, c := range []struct{ host, dst, rule string }{
		{"Example.com", "0.0.0.0:443", "domain"},
		{"a.example.com.", "0.0.0.0:8500", "domain"},
		{"badexample.com", "0.0.0.0:443", "app"},
		{"example.com", "0.0.0.0:444", "app"},
		{"only.sub", "0.0.0.0:443", "app"},
		{"x.only.sub", "0.0.0.0:443", "sub"},
		{"", "10.2.3.4:5000", "net"},
		{"", "1.1.1.1:5000", "net"},
		{"", "1.1.1.2:5000", "app"},
		{"", "1.1.1.2:80", "low"},
	} {
		if v := s.decide([]string{tg}, c.host, netip.MustParseAddrPort(c.dst)); v.Rule != c.rule {
			t.Errorf("%s %s: %+v, ждали %s", c.host, c.dst, v, c.rule)
		}
	}
}

func TestBadRules(t *testing.T) {
	direct := target{Action: actionDirect}
	for name, r := range map[string]ruleSpec{
		"пустое":              {ID: "x", target: direct},
		"программы и адреса":  {ID: "x", Apps: []string{"a.exe"}, Ports: []string{"1"}, target: direct},
		"порт 0":              {ID: "x", Ports: []string{"0"}, target: direct},
		"диапазон наоборот":   {ID: "x", Ports: []string{"9:1"}, target: direct},
		"пустой диапазон":     {ID: "x", Ports: []string{":"}, target: direct},
		"не адрес":            {ID: "x", CIDRs: []string{"a.b"}, target: direct},
		"нет цели":            {ID: "x", Apps: []string{"a.exe"}},
		"группа без id":       {ID: "x", Apps: []string{"a.exe"}, target: target{Action: actionGroup}},
		"пустая строка в app": {ID: "x", Apps: []string{" "}, target: direct},
	} {
		if _, err := compileRules([]ruleSpec{r}, nil, direct); err == nil {
			t.Errorf("%s: принято", name)
		}
	}
}

// Пустой protect пустил бы напрямую все программы с неизвестным путём.
func TestEmptyProtect(t *testing.T) {
	if _, err := compileRules(nil, []string{"xray.exe", " "}, target{Action: actionBlock}); err == nil {
		t.Error("принято")
	}
}
