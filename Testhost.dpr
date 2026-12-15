program Testhost;

uses
  Forms,
  THost in 'THost.pas' {HostMain},
  GamesInfo in 'GamesInfo.pas',
  VGAP_Universe in '..\vp_self\VGAP_Universe.pas',
  VGAP_TPS in '..\vp_self\Vgap_tps.pas',
  RunHost in '..\vp_self\RunHost.pas',
  VGAP_CNS in '..\vp_self\Vgap_cns.pas',
  VGAP_DTA in '..\vp_self\Vgap_dta.pas',
  MessScan in '..\vp_self\MessScan.pas',
  Useful in '..\vp_self\Useful.pas',
  links in '..\vp_self\links.pas',
  reader in '..\vp_self\reader.pas';

{$R *.RES}

begin
  Application.Initialize;
  Application.Title := 'Test Host v1.2';
  Application.CreateForm(THostMain, HostMain);
  Application.Run;
end.
