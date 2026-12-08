package payment

import (
	"context"
	"testing"

	adminv1 "github.com/NovaWorks/zcard-next/server/api/admin/v1"
	"github.com/NovaWorks/zcard-next/server/internal/data/ent/order"
	"github.com/NovaWorks/zcard-next/server/internal/data/ent/payment"
	"github.com/NovaWorks/zcard-next/server/internal/mods/payment/adapter"
)

func TestManualQRReceiptRequiresExplicitConfirmation(t *testing.T) {
	d, repo, _, _, lifecycle, _ := newCallbackEnv(t)
	ctx := context.Background()
	driver := adapter.ManualQRDriver
	ch := d.Client.PaymentChannel.Create().SetName("微信收款").SetCode("wechat-static").
		SetDriver(driver).SetConfig([]byte("{}")).SetEnabled(true).SaveX(ctx)
	ord, p := seedPendingOrder(t, d, ch.Code, 1000)
	d.Client.Payment.UpdateOneID(p.ID).SetChannelID(ch.ID).SetDriverSnapshot(driver).SaveX(ctx)
	svc := NewAdminPaymentService(repo, d)

	if channelAllows(ch, sceneMemberRecharge) || channelAllows(ch, sceneSupplyRecharge) {
		t.Fatal("manual QR must only be available for purchases")
	}
	if _, err := svc.CapturePayment(ctx, &adminv1.CapturePaymentRequest{Id: p.ID}); err == nil {
		t.Fatal("ordinary capture confirmed an unverified receipt")
	}
	if err := repo.HandleCallback(ctx, p.ID, CallbackFact{Channel: ch.Code, Amount: 1000, Currency: "CNY", Success: true}); err == nil {
		t.Fatal("callback confirmed an unverified receipt")
	}
	if got := d.Client.Payment.GetX(ctx, p.ID); got.Status != payment.StatusPending || len(lifecycle.markPaidCalls) != 0 {
		t.Fatal("payment changed without explicit confirmation")
	}
	req := &adminv1.CapturePaymentRequest{Id: p.ID, ConfirmManualReceipt: true}
	for i := 0; i < 2; i++ {
		got, err := svc.CapturePayment(ctx, req)
		if err != nil || got.GetStatus() != "success" || got.GetChargedCents() != 1000 {
			t.Fatalf("confirm receipt: %+v, %v", got, err)
		}
	}
	if len(lifecycle.markPaidCalls) != 1 || lifecycle.markPaidCalls[0] != ord.OrderNo {
		t.Fatalf("unexpected settlement calls: %v", lifecycle.markPaidCalls)
	}

	closed, pending := seedPendingOrder(t, d, ch.Code, 1000)
	d.Client.Order.UpdateOneID(closed.ID).SetStatus(order.StatusCanceled).SaveX(ctx)
	d.Client.Payment.UpdateOneID(pending.ID).SetChannelID(ch.ID).SetDriverSnapshot(driver).SaveX(ctx)
	if _, err := svc.CapturePayment(ctx, &adminv1.CapturePaymentRequest{Id: pending.ID, ConfirmManualReceipt: true}); err == nil {
		t.Fatal("confirmed a receipt for a canceled order")
	}
	if got := d.Client.Payment.GetX(ctx, pending.ID); got.Status != payment.StatusPending || len(lifecycle.markPaidCalls) != 1 {
		t.Fatal("canceled order payment changed after rejected confirmation")
	}
}
