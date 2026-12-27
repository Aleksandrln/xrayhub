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
		appRule("one", false, `D:\Games\Dota\launcher.exe`),
		appRule("bare", false, `E:\Games`))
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
		{"путь без разделителя — папка", "bare", reasonFolder, []string{`E:\Games\sub\x.exe`}},
		{"он же — файл", "bare", reasonExe, []string{`E:\Games`}},
		{"похожее имя пути без разделителя", "others", reasonOthers, []string{`E:\Games2\x.exe`}},
		{"потомок программы из папки", "dota", reasonChild, []string{curl, game}},
		{"своё правило важнее предка", "tree", reasonExe, []string{tg, game}},
		{"ядро по имени", "", reasonProtect, []string{`E:\bin\xray.exe`, tg}},
		{"ядро по пути", "", reasonProtect, []string{`C:\hub\router.exe`}},
		{"программа не найдена", "others", reasonOthers, nil},
		{"путь неизвестен", "tree", reasonChild, []string{"", tg}},
	} {
		if v, _ := s.decide(c.chain, "", netip.AddrPort{}); v.Rule != c.rule || v.Reason != c.reason {
			t.Errorf("%s: %+v", c.name, v)
		}
	}
}

// Правило с Obey уступает правилу предка с Children, кроме «напрямую»; решает ближайшее правило без Obey, нет такого —
// последнее найденное.
func TestObey(t *testing.T) {
	const term, cmd, shell = `C:\Apps\term.exe`, `C:\Windows\cmd.exe`, `C:\Windows\explorer.exe`
	obey := func(r ruleSpec) ruleSpec { r.Obey = true; return r }
	site := ruleSpec{ID: "site", Ports: []string{"53"}, target: target{Action: actionDirect}}
	own, direct, top := appRule("curl", false, curl), appRule("term", true, term), appRule("shell", true, shell)
	tree, block := direct, direct
	tree.target, top.target = target{actionGroup, "g1"}, target{actionGroup, "g2"}
	block.target = target{Action: actionBlock}
	alone, plainCmd := appRule("term", false, term), appRule("cmd", false, cmd)
	for _, c := range []struct {
		name, rule, reason string
		rules              []ruleSpec
		chain              []string
	}{
		{"своё важнее", "curl", reasonExe, []ruleSpec{own, tree}, []string{curl, term}},
		{"уступает предку", "term", reasonChild, []ruleSpec{obey(own), tree}, []string{curl, term}},
		{"через программу без правила", "term", reasonChild, []ruleSpec{obey(own), tree}, []string{curl, cmd, term}},
		{"предков с правилом нет", "curl", reasonExe, []ruleSpec{obey(own), tree}, []string{curl, shell}},
		{"правило предка — не для потомков", "curl", reasonExe, []ruleSpec{obey(own), alone, top},
			[]string{curl, term, shell}},
		{"решает ближайший", "term", reasonChild, []ruleSpec{obey(own), tree, top}, []string{curl, term, shell}},
		{"предок тоже уступает", "shell", reasonChild, []ruleSpec{obey(own), obey(tree), top},
			[]string{curl, term, shell}},
		{"предку уступать некому", "term", reasonChild, []ruleSpec{obey(own), obey(tree)}, []string{curl, term, shell}},
		{"уступающий предок не для потомков", "term", reasonChild, []ruleSpec{obey(plainCmd), tree},
			[]string{curl, cmd, term}},
		{"и выше правил нет", "others", reasonOthers, []ruleSpec{obey(plainCmd), tree}, []string{curl, cmd}},
		{"блокировке уступает", "term", reasonChild, []ruleSpec{obey(own), block}, []string{curl, term}},
		{"«напрямую» предка не важнее", "curl", reasonExe, []ruleSpec{obey(own), direct}, []string{curl, term}},
		{"«напрямую» предка — конец поиска", "curl", reasonExe, []ruleSpec{obey(own), direct, top},
			[]string{curl, term, shell}},
		{"«напрямую» предка тоже уступает", "shell", reasonChild, []ruleSpec{obey(own), obey(direct), top},
			[]string{curl, term, shell}},
		{"«напрямую» предка — программе без правила", "term", reasonChild, []ruleSpec{direct}, []string{curl, term}},
		{"ядро", "", reasonProtect, []ruleSpec{obey(own), tree}, []string{"xray.exe", term}},
		{"правило адреса", "site", reasonSite, []ruleSpec{obey(own), tree, site}, []string{curl, term}},
	} {
		dst := netip.MustParseAddrPort("1.1.1.1:53")
		if v, _ := mustRules(t, c.rules...).decide(c.chain, "", dst); v.Rule != c.rule || v.Reason != c.reason {
			t.Errorf("%s: %+v", c.name, v)
		}
	}
}

// final — ждать ли ещё неизвестных предков.
func TestDecisionIsFinal(t *testing.T) {
	tree := appRule("tree", true, tg)
	site := ruleSpec{ID: "site", Ports: []string{"53"}, target: target{Action: actionDirect}}
	obey := appRule("own", false, curl)
	obey.Obey = true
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
		{"своё правило уступает предку", []ruleSpec{tree, obey}, []string{curl}, 443, false},
		{"уступает, но правил для потомков нет", []ruleSpec{obey}, []string{curl}, 443, true},
		{"уступило предку", []ruleSpec{tree, obey}, []string{curl, tg}, 443, true},
		{"решил предок", []ruleSpec{tree}, []string{curl, tg}, 443, true},
		{"правило адреса", []ruleSpec{tree, site}, []string{curl}, 53, true},
		{"ядро", []ruleSpec{tree}, []string{"xray.exe"}, 443, true},
	} {
		dst := netip.AddrPortFrom(netip.MustParseAddr("1.1.1.1"), c.port)
		if _, final := mustRules(t, c.rules...).decide(c.chain, "", dst); final != c.final {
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
		site("low", nil, nil, []string{"1:80"}))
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
		if v, _ := s.decide([]string{tg}, c.host, netip.MustParseAddrPort(c.dst)); v.Rule != c.rule {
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
		"открытый диапазон":   {ID: "x", Ports: []string{"9:"}, target: direct},
		"порт больше 65535":   {ID: "x", Ports: []string{"70000"}, target: direct},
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
