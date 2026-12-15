unit VGAP_DTA;
{Данные для показывалки}
{$A-}
interface
uses VGAP_CNS,Windows,Graphics,Classes,SYSUtils,
     Useful,Math,VGAP_TPS;

type
  TDrawStyle = (
                 tpPlanetNames,tpPlanetNumbers,
                 tpShips,tpShipHeading { Ship heading },
                 tpIonStorms,tpIonStormHeading,
                 tpMines
               );

type VGAPObjects = (
                   cl_EnemyRace1,cl_EnemyRace2,cl_EnemyRace3,
                   cl_EnemyRace4,cl_EnemyRace5,cl_EnemyRace6,
                   cl_EnemyRace7,cl_EnemyRace8,cl_EnemyRace9,
                   cl_EnemyRaceA,cl_EnemyRaceB,

                   cl_UnknownPlanet,cl_SlowIonStorm,
                   cl_OwnPlanet,cl_OwnShip,cl_EnemyShip
                   );
const ColorPane : array[VGAPObjects] of TColor=
(
 clRed,clRed,clRed,
 clRed,clRed,clRed,
 clRed,clRed,clRed,
 clRed,clRed,
 clWhite,clGreen,clYellow,clYellow,clRed
);

const uPlanet   = 1 ;
      uShip     = 2 ;
      uIonStorm = 3 ;
      uBase     = 4 ;
      uMines    = 5 ;

{Планета и все ее прибамбасы}
type P_STORM_DATA = ^ T_STORM_DATA;

type
  TShip= class;

  TVGAP_Object = class(TObject)
    ObjType : word;
    X,Y : integer ;
    constructor Create(Obj:word) ;
    function Visible(const V:TRect;Zoom:single):boolean;virtual;abstract;
    procedure Draw(const Canvas:TCanvas;Zoom:single);virtual;abstract;

    function Dist(_X,_Y : integer):single; virtual;
    function CreateFuture:TVGAP_Object ;virtual;abstract;
  end;

  TBase = class(TVGAP_Object)
    Base:PBASETYPE;
    Percent:PBASETYPE;
    constructor Create(_Base : PBASETYPE);
    function CreateFuture:TVGAP_Object ;override;
  end ;

  TPlanet = class(TVGAP_Object)
 {Типичный представитель неизвестной планеты}
    Ind : word ;
    Data: PPLANTYPE;
    Percent:PPlanType ;
    Base: TBase ;
    Ship : TShip;
    PlanetName : PString ;
    constructor Create(_X,_Y:word;_Ind : word);
    function Visible(const V:TRect;Zoom:single):boolean;override;
    procedure Draw(const Canvas:TCanvas;Zoom:single);override ;
    destructor Destroy ; override;
    function CreateFuture:TVGAP_Object ;override;
  end ;
  TShip= class(TVGAP_Object)
    Data: PSHIPTYPE;
    Percent:PSHIPTYPE;
    InternalName : PString ;
    Planet : TPlanet ;
    Next : TShip ;
    Acselerat : boolean ;
    Trusting : integer;
    Mass : smallint;
    constructor Create(_X,_Y:integer);
    function Visible(const V:TRect;Zoom:single):boolean;override;
    procedure Draw(const Canvas:TCanvas;Zoom:single);override ;
    destructor Destroy ; override;
    function CreateFuture:TVGAP_Object ;override;
  end ;

type
  TIonStorm = class(TVGAP_Object)
    Data : T_STORM_DATA ;
    constructor Create(_Data : P_STORM_DATA);
    function Visible(const V:TRect;Zoom:single):boolean;override;
    procedure Draw(const Canvas:TCanvas;Zoom:single);override;
    function CreateFuture:TVGAP_Object ;override;
  end  ;

  TMinefield  = class(TVGAP_Object)
    MineNumber:longint;
    Center : TPoint;
    Radius    : word ;
    Owner     : word ;
    Web       : boolean ;
    constructor Create(X,Y :word;_radius:longint;_Owner: word; _Web : boolean);

    function Visible(const V:TRect;Zoom:single):boolean;override;
    procedure Draw(const Canvas:TCanvas;Zoom:single);override;
  end  ;

  TUFO = class(TVGAP_Object)
    Center : TPoint ;
    constructor Create(_Center:TPoint);

    function Visible(const V:TRect;Zoom:single):boolean;override;
    procedure Draw(const Canvas:TCanvas;Zoom:single);override;
  end  ;

var
    DrawingStyle : set of TDrawStyle ;

const       CurrPL: smallint  = 2;

implementation

constructor TVGAP_Object.Create(Obj:word) ;
begin
  inherited Create ;
  ObjType := Obj ;
end ;

function TVGAP_Object.Dist(_X,_Y : integer):single;
var TX,TY : integer;
begin
   Tx := X-_X ;TY := Y-_Y ;
   Dist := sqrt(TX*TX+TY*TY)
end ;

function TBase.CreateFuture:TVGAP_Object ;
var T : TBase;
    _B : PBaseType ;
begin
  New(_B);Move(Base^,_B^,SizeOf(_B^));
  T := TBase.Create(_B);

  CreateFuture := T ;
end ;

constructor TBase.Create;
begin
  inherited Create(uBase) ;
  Base := _Base ;
end ;

{Планета неизвестная и все ее прибамбасы}
function TPlanet.CreateFuture:TVGAP_Object ;
begin
  CreateFuture := nil ;
end ;

constructor TPlanet.Create(_X,_Y:word;_Ind : word);
begin
  inherited Create(uPlanet) ;
  X := _X;Y := _Y ;Ind := _Ind ;
end ;

procedure TPlanet.Draw(const Canvas:TCanvas;Zoom:single);
var Col : TColor ;
    _X,_Y : integer ;
    D : word ;
begin
  if Data <> nil then begin
    if Data^.pNum = 0 then Col := ColorPane[cl_UnknownPlanet]
    else if Data^.pNum = CurrPL then Col := ColorPane[cl_OwnPlanet]
    else Col := ColorPane[VGAPObjects(Data^.pNum)];
  end else
    Col := ColorPane[cl_UnknownPlanet];
  _X := Round(X*Zoom) ;_Y:= Round((MAX_MAP_X_SIZE-Y)*Zoom);
  if Zoom < 0.6 then begin
     Canvas.Pixels[_X,_Y]:= Col ;
  end else begin
     Canvas.Pen.Color :=Col;
     Canvas.Brush.Color :=Col;
     if Zoom < 1 then D := 1 else D := 2 ;
     if (tpPlanetNames in DrawingStyle)or(tpPlanetNumbers in DrawingStyle)
     then begin
       Canvas.Font.Color := Col;
       if Zoom < 1 then begin
        Canvas.Font.Size := 6;
       end else
        Canvas.Font.Size := 8;
       Windows.SetBkMode(Canvas.Handle, TRANSPARENT);
       if (tpPlanetNames in DrawingStyle) then
         Canvas.TextOut(_X-D*2,_Y+D,PlanetName^);
       if (tpPlanetNumbers in DrawingStyle) then
         Canvas.TextOut(_X-D*2,_Y-10-D*2,Format('%d',[Ind]));
     end ;
     Canvas.Ellipse(_X-d,_Y-d,_X+d,_Y+d);
  end ;
end ;

function PointVisible(const V : TRect;P:TPoint):boolean ;
begin
  PointVisible := (V.Left  <=P.X) and
                  (V.Right >=P.X) and
                  (V.Top   <=P.Y) and
                  (V.Bottom>=P.Y)
end ;

function RectsVisible(const V:TRect;Tx,Ty,Bx,By:integer):boolean;
var _Tx,_Ty,_Bx,_By : integer;
begin
  RectsVisible := False ;
  _Tx := Min(Tx,Bx);_Bx := Max(Tx,Bx);
  _Ty := Min(Ty,By);_By := Max(Ty,By);
  if Max(_Tx,V.Left)> Min(_Bx,V.Right) then Exit;
  if Max(_Ty,V.Top)> Min(_By,V.Bottom) then Exit;
  RectsVisible := true ;
end ;

function TPlanet.Visible(const V:TRect;Zoom:single):boolean;
var _Y : word ;
begin
  _Y := MAX_MAP_X_SIZE-Y;
  if Zoom < 0.6 then
    Visible := PointVisible(V,Point(Round(X*Zoom),Round(_Y*Zoom)))
  else begin
    Visible := RectsVisible(V,
                 Round(X*Zoom)-1,Round(_Y*Zoom)-14,
                 Round(X*Zoom)+40,Round(_Y*Zoom)+10
               );
  end
end ;

destructor TPlanet.Destroy ;
begin
  if Data <> nil then
    Dispose(Data);
  inherited Destroy ;
end ;

function TShip.CreateFuture:TVGAP_Object ;
begin
  CreateFuture := nil
end ;
constructor TShip.Create(_X,_Y:integer);
begin
  inherited Create(uShip);
  X := _X ; Y := _Y ;
end ;

function TShip.Visible(const V:TRect;Zoom:single):boolean;
begin
  Visible := False ;
  if tpShips in DrawingStyle then begin
    if tpShipHeading in DrawingStyle then begin
      Visible := RectsVisible(V,
               Round(Data^.Xship*Zoom),Round((MAX_MAP_X_SIZE-Data^.yship)*Zoom),
               Round((Data^.Xship+Data^.XWay)*Zoom),Round((MAX_MAP_X_SIZE-(Data^.yship+Data^.yWay))*Zoom)
              );
    end else begin
      Visible := PointVisible(V, Point(Round(Data^.Xship*Zoom),
                                 Round((MAX_MAP_X_SIZE-Data^.yship)*Zoom)));
    end
  end
end ;

procedure TShip.Draw(const Canvas:TCanvas;Zoom:single);
var Col : TColor ;
    _X,_Y,D : integer ;
begin
    if Data^.pNum = CurrPL then
      Col := ColorPane[cl_OwnShip]
    else
      Col := ColorPane[VGAPObjects(Data^.pNum)];

    _X := Round(Data^.Xship*Zoom) ;
    _Y := Round((MAX_MAP_X_SIZE-Data^.yShip)*Zoom);
    Canvas.Pen.Color := Col ;
    Canvas.Brush.Color := Col ;
    if tpShipHeading in DrawingStyle then begin
        Canvas.MoveTo(_X,_Y);
        Canvas.LineTo(Round((Data^.XWay+Data^.xShip)*Zoom),
                      Round((MAX_MAP_X_SIZE-(Data^.yShip+Data^.yWay))*Zoom));
    end ;

  if Next = nil then begin
    if Planet <> nil then begin
      if Zoom < 0.6 then D := 2
      else if Zoom > 1.5 then D := 5 else D := 3 ;

      Canvas.Arc( Round(_X-D),
                Round(_Y-D),
                Round(_X+D),
                Round(_Y+D),
                0,0,0,0)
    end else begin
      if Zoom < 0.6 then
        Canvas.Pixels[_X,_Y]
      else begin
        if Zoom > 1.5 then D := 2 else D := 1 ;
        Canvas.Brush.Color := Col ;
        Canvas.FillRect(Rect(_X-D,_Y-D,_X+D,_Y+D));
      end ;
    end
  end ;
end ;

destructor TShip.Destroy ;
begin
  if Data <> nil then
    Dispose(Data);
  DisposeStr(InternalName);
  inherited Destroy ;
end ;

{Ионные шторма}
{    Center : TPoint ;
    Radius,Strength:word;
    Vector : TPoint ;
    Speed : word ;}
function TIonStorm.CreateFuture:TVGAP_Object ;
begin
  CreateFuture := nil
end ;

constructor TIonStorm.Create(_Data : P_STORM_DATA);
begin
  inherited Create(uIonStorm);
  Move(Data,_Data^,SizeOf(Data));
end ;

function TIonStorm.Visible(const V:TRect;Zoom:single):boolean;
begin
  Visible := RectsVisible(V,
                            Round((X-Data.Radius)*Zoom),Round((MAX_MAP_X_SIZE-Y-Data.Radius)*Zoom),
                            Round((X+Data.Radius)*Zoom),Round((MAX_MAP_X_SIZE-Y+Data.Radius)*Zoom))
end ;
procedure TIonStorm.Draw(const Canvas:TCanvas;Zoom:single);
Var CenterY: word ;
begin
  CenterY := MAX_MAP_X_SIZE-Y;
  With Canvas do begin
     Pen.Color := ColorPane[cl_SlowIonStorm];
     Arc( Round((X-Data.Radius)*Zoom),
          Round((CenterY-Data.Radius)*Zoom),
          Round((X+Data.Radius)*Zoom),
          Round((CenterY+Data.Radius)*Zoom),
          0,0,0,0);
     MoveTo(Round(X*Zoom),Round(CenterY*Zoom));
//     LineTo(Round((X+Vector.X)*Zoom),Round((CenterY+Vector.Y)*Zoom));
  end ;
end ;

constructor TMinefield.Create(X,Y:word;_radius:longint;_Owner: word;_Web:boolean);
begin
  inherited Create(uIonStorm);
  Center.X := X; Center.Y := Y ;
  Owner := _Owner ; Web := _Web ;
  Radius := _Radius;
  MineNumber :=sqr(_radius);
end ;

function    TMinefield.Visible(const V:TRect;Zoom:single):boolean;
begin
  Visible := RectsVisible(V,
                            Round((X-Radius)*Zoom),Round((MAX_MAP_X_SIZE-Y-Radius)*Zoom),
                            Round((X+Radius)*Zoom),Round((MAX_MAP_X_SIZE-Y+Radius)*Zoom))
end ;

procedure   TMinefield.Draw(const Canvas:TCanvas;Zoom:single);
Var CenterY: word ;
    radius : word ;
begin
  CenterY := MAX_MAP_X_SIZE-Y;
  With Canvas do begin
     Pen.Color := ColorPane[cl_SlowIonStorm];
     Arc( Round((X-Radius)*Zoom),
          Round((CenterY-Radius)*Zoom),
          Round((X+Radius)*Zoom),
          Round((CenterY+Radius)*Zoom),
          0,0,0,0);
  end ;
end ;

constructor TUFO.Create(_Center:TPoint);
begin
  inherited Create(uIonStorm);
  Center := _Center ;
end ;

function TUFO.Visible(const V:TRect;Zoom:single):boolean;
begin
  Visible := RectsVisible(V,
                            Round((X-10)*Zoom),Round((MAX_MAP_X_SIZE-Y-10)*Zoom),
                            Round((X+10)*Zoom),Round((MAX_MAP_X_SIZE-Y+10)*Zoom))
end ;

procedure TUFO.Draw(const Canvas:TCanvas;Zoom:single);
begin
end ;

end.
