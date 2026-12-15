unit links;

interface
Uses stdctrls,SysUtils,Graphics,controls,Useful;

type type_types = ( type_PString,type_smallint,
                    type_Longint, type_Const,type_3Char);

type TLink = class(TObject)
       Src1   : TObject ;
       Disp   : integer ;
       TP     : type_types ;
       {применить полученый рез}

       Constructor Create(_Src1:TObject;var _D;_Tp : type_types);
       function GetString  : string; virtual ;
       function GetColor   : integer ;
       function GetPointer : pointer ;
       procedure ApplyString(const S : string);
     end ;

     PPStringArray = ^TPStringArray ;
     TPStringArray = array[0..500] of PString;

     TComboLink = class(TLink)
       Names: PPStringArray;
       Max : integer;
       Constructor Create( _Src1:TObject;var _D;
                 _Name :PPStringArray;_Max:integer);
       function GetString  : string; override;
     end ;
     TConstLink = class(TLink)
       Constructor Create( _Src1:TObject);
     end ;

     TLinkStore = class(TTheCollection)
       {Перетащить все значения из Линка на экран}
       procedure LinkApply(Base:pointer);
       {Поместить все с линка обратно}
       procedure LinkUpdate(Base,Color :pointer);
       procedure Show(Sh:boolean);
     end ;


var LinkBasePointer : pointer ;
var BaseColors  : pointer ;
implementation

Constructor TLink.Create(_Src1:TObject;var _D;_Tp : type_types);
begin
  inherited Create;
  Src1:= _Src1;
  Disp := longint(@_D)-Longint(LinkBasePointer);
  Tp := _Tp;
end ;

function TLink.GetPointer:pointer;
begin
  GetPointer :=  Pointer(Disp+longint(LinkBasePointer));
end ;
function TLink.GetColor:integer;
begin
  if BaseColors = nil then GetColor := clBlack
  else
    GetColor:= integer(Pointer(Disp+longint(BaseColors))^);
end ;

function TLink.GetString;
var PP : pointer ;
begin
  PP := GetPointer ;
  Case Tp of
    type_3Char:   begin
      GetString := Char(Pointer(Longint(PP)+0)^)+
                   Char(Pointer(Longint(PP)+1)^)+
                   Char(Pointer(Longint(PP)+2)^)
    end ;
    type_PString: begin
      if PString(PP^) <> nil then
        GetString := PString(PP)^
      else
        GetString := ''
    end;
    type_smallint: begin
      GetString := format('%d',[smallint(PP^)])
    end;
    type_Longint: begin
      GetString := format('%d',[Longint(PP^)])
    end;
  end ;
end ;
procedure TLink.ApplyString(const S : string);
var PP : pointer ;
    I,Code : integer;
    SS : string[6];
begin
  PP := GetPointer ;

  Case Tp of
    type_3Char:   begin
      if Length(S)<3 then SS := S+'   '
      else SS := S ;
      Char(Pointer(Longint(PP)+0)^):=SS[1];
      Char(Pointer(Longint(PP)+1)^):= SS[2];
      Char(Pointer(Longint(PP)+2)^):= SS[3];
    end;
    type_PString: begin
      if PString(PP^) <> nil then DisposeStr(PString(PP^));
      PString(PP^) := NewStr(S);
    end;
    type_Smallint: begin
      val(S,I,Code);
      if Code = 0 then
        smallint(PP^) := I;
    end;
    type_Longint: begin
      val(S,I,Code);
      if Code = 0 then
        longint(PP^) := I;
    end;
  end ;
end ;

procedure TLinkStore.LinkApply(Base:pointer);
var I : integer;
begin
  LinkBasePointer := Base;
  if Base <> nil then
  for I := 0 to Count-1 do
  with TLink(Items[i]) do begin
    if Src1.ClassInfo = TEdit.ClassInfo then
      with TEdit(Src1) do begin
        if Modified then begin
          Modified := False;
          ApplyString(Text);
        end ;
      end ;
  end ;
end ;

procedure TLinkStore.LinkUpdate(Base,Color:pointer);
var I : integer ;
    Col : integer;
    S : string ;
begin
  LinkBasePointer := Base;
  BaseColors := Color ;
  for I := 0 to Count-1 do
  with TLink(Items[i]) do begin
    Col := clRed ; //GetColor;
    if Src1.ClassInfo = TEdit.ClassInfo then
      with TEdit(Src1) do begin
        Font.Color := Col;
        S := GetString ;
        if Text <> S then Text := S;
      end
    else if Src1.ClassInfo = TStaticText.ClassInfo then
      with TStaticText(Src1) do begin
        Font.Color := Col;
        if TP <>type_Const then begin
          S := GetString ;
          if Caption<> S then Caption := S;
        end
      end ;
  end ;
end ;

{TComboLink}
Constructor TComboLink.Create (_Src1:TObject;var _D;
                 _Name :PPStringArray;_Max:integer);
begin
  inherited Create(_Src1,_D,type_smallint);
  Names := _Name ;Max := _Max;
end ;

function TComboLink.GetString  : string;
var p : integer;
begin
  P :=word(GetPointer^);
  if P <= Max then
    GetString := Names[smallint(GetPointer^)]^
  else
    GetString := 'ERROR';
end ;

procedure TLinkStore.Show(Sh:boolean);
var i : integer;
begin
  for I := 0 to Count-1 do
  with TControl(TLink(Items[i]).Src1) do
    if (not Visible) and Sh then Show
    else if Visible and (not Sh) then Hide
end ;
Constructor TConstLink.Create( _Src1:TObject);
begin
  inherited Create(_Src1,_Src1,type_Const);
  Disp := 0 ;
end ;

end.
