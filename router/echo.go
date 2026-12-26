package main

import (
	"net/netip"

	"github.com/sagernet/sing-tun/gtcpip/header"
)

const hopLimit = 64

// echoPacket — запрос или ответ ping; packet — пакет IP целиком.
type echoPacket struct {
	packet   []byte
	src, dst netip.Addr
	id, seq  uint16
}

func parseEcho(packet []byte) (echoPacket, bool) {
	switch header.IPVersion(packet) {
	case header.IPv4Version:
		ip := header.IPv4(packet)
		if !ip.IsValid(len(packet)) || ip.TransportProtocol() != header.ICMPv4ProtocolNumber ||
			len(ip.Payload()) < header.ICMPv4MinimumSize {
			return echoPacket{}, false
		}
		icmp := header.ICMPv4(ip.Payload())
		return echoPacket{packet, ip.SourceAddr(), ip.DestinationAddr(), icmp.Ident(), icmp.Sequence()},
			icmp.Type() == header.ICMPv4Echo || icmp.Type() == header.ICMPv4EchoReply
	case header.IPv6Version:
		ip := header.IPv6(packet)
		if !ip.IsValid(len(packet)) || ip.TransportProtocol() != header.ICMPv6ProtocolNumber ||
			len(ip.Payload()) < header.ICMPv6EchoMinimumSize {
			return echoPacket{}, false
		}
		icmp := header.ICMPv6(ip.Payload())
		return echoPacket{packet, ip.SourceAddr(), ip.DestinationAddr(), icmp.Ident(), icmp.Sequence()},
			icmp.Type() == header.ICMPv6EchoRequest || icmp.Type() == header.ICMPv6EchoReply
	}
	return echoPacket{}, false
}

// readdress меняет адреса пакета ICMP и пересчитывает контрольные суммы.
func readdress(packet []byte, src, dst netip.Addr) {
	if header.IPVersion(packet) == header.IPv4Version {
		ip := header.IPv4(packet)
		ip.SetSourceAddr(src)
		ip.SetDestinationAddr(dst)
		ip.SetChecksum(0)
		ip.SetChecksum(^ip.CalculateChecksum())
		icmp := header.ICMPv4(ip.Payload())
		icmp.SetChecksum(header.ICMPv4Checksum(icmp, 0))
		return
	}
	ip := header.IPv6(packet)
	ip.SetSourceAddr(src)
	ip.SetDestinationAddr(dst)
	icmp := header.ICMPv6(ip.Payload())
	icmp.SetChecksum(header.ICMPv6Checksum(header.ICMPv6ChecksumParams{
		Header: icmp, Src: ip.SourceAddressSlice(), Dst: ip.DestinationAddressSlice()}))
}

// toReply превращает запрос в ответ на него.
func toReply(e echoPacket) {
	if e.dst.Is4() {
		header.ICMPv4(header.IPv4(e.packet).Payload()).SetType(header.ICMPv4EchoReply)
	} else {
		header.ICMPv6(header.IPv6(e.packet).Payload()).SetType(header.ICMPv6EchoReply)
	}
	readdress(e.packet, e.dst, e.src)
}

// unreachable — ответ «узел недоступен» от имени адресата, с началом запроса внутри.
func unreachable(e echoPacket) []byte {
	if e.dst.Is4() {
		size := header.IPv4MinimumSize + header.ICMPv4MinimumSize
		inner := e.packet[:min(len(e.packet), header.IPv4MinimumProcessableDatagramSize-size)]
		b := append(make([]byte, size), inner...)
		header.IPv4(b).Encode(&header.IPv4Fields{TotalLength: uint16(len(b)), TTL: hopLimit,
			Protocol: uint8(header.ICMPv4ProtocolNumber)})
		icmp := header.ICMPv4(b[header.IPv4MinimumSize:])
		icmp.SetType(header.ICMPv4DstUnreachable)
		icmp.SetCode(header.ICMPv4HostUnreachable)
		readdress(b, e.dst, e.src)
		return b
	}
	size := header.IPv6MinimumSize + header.ICMPv6ErrorHeaderSize
	inner := e.packet[:min(len(e.packet), header.IPv6MinimumMTU-size)]
	b := append(make([]byte, size), inner...)
	header.IPv6(b).Encode(&header.IPv6Fields{PayloadLength: uint16(len(b) - header.IPv6MinimumSize),
		TransportProtocol: header.ICMPv6ProtocolNumber, HopLimit: hopLimit})
	icmp := header.ICMPv6(b[header.IPv6MinimumSize:])
	icmp.SetType(header.ICMPv6DstUnreachable)
	icmp.SetCode(header.ICMPv6AddressUnreachable)
	readdress(b, e.dst, e.src)
	return b
}
