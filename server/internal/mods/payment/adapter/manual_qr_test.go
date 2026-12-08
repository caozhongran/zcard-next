package adapter

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"github.com/NovaWorks/zcard-next/server/internal/mods/payment/port"
)

func TestManualQRCreatePayment(t *testing.T) {
	driver := NewManualQR()
	if driver.Type() != "manual_qr" || driver.Meta().Name != "微信扫码收款（人工核销）" {
		t.Fatal("unexpected driver metadata")
	}
	deadline := time.Now()
	for _, tc := range []struct {
		name, raw, image, instructions string
	}{
		{"defaults", "{}", "/wechat-pay-qr.jpg", manualQRInstructions},
		{"empty config", "", "/wechat-pay-qr.jpg", manualQRInstructions},
		{"blank fields", `{"qr_image_url":" ","instructions":""}`, "/wechat-pay-qr.jpg", manualQRInstructions},
		{"custom", `{"qr_image_url":"https://example.com/receive?id=1","instructions":"备注订单号"}`, "https://example.com/receive?id=1", "备注订单号"},
		{"local", `{"qr_image_url":"/uploads/wechat.png"}`, "/uploads/wechat.png", manualQRInstructions},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cfg := json.RawMessage(tc.raw)
			if err := driver.ValidateConfig(cfg); err != nil {
				t.Fatal(err)
			}
			info, err := driver.CreatePayment(context.Background(), port.CreatePaymentRequest{Config: cfg, Deadline: deadline})
			if err != nil {
				t.Fatal(err)
			}
			if info.Type != "qrcode" || info.ChannelOrderNo != "" || !info.Deadline.Equal(deadline) {
				t.Fatalf("unexpected payment info: %+v", info)
			}
			var payload map[string]string
			if err := json.Unmarshal(info.Payload, &payload); err != nil {
				t.Fatal(err)
			}
			if payload["qr_image_url"] != tc.image || payload["instructions"] != tc.instructions {
				t.Fatalf("unexpected payload: %s", info.Payload)
			}
		})
	}
}

func TestManualQRRejectsInvalidConfig(t *testing.T) {
	driver := NewManualQR()
	for _, raw := range []string{
		`{`, `{"qr_image_url":1}`, `{"qr_image_url":"javascript:alert(1)"}`,
		`{"qr_image_url":"//example.com/qr.jpg"}`, `{"qr_image_url":"https:///qr.jpg"}`,
		`{"qr_image_url":"/\\example.com/qr.jpg"}`,
	} {
		cfg := json.RawMessage(raw)
		if err := driver.ValidateConfig(cfg); err == nil {
			t.Errorf("ValidateConfig accepted %s", raw)
		}
		if _, err := driver.CreatePayment(context.Background(), port.CreatePaymentRequest{Config: cfg}); err == nil {
			t.Errorf("CreatePayment accepted %s", raw)
		}
	}
}
