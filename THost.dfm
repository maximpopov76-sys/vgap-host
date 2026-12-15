object HostMain: THostMain
  Left = 581
  Top = 141
  Width = 429
  Height = 362
  Color = clBtnFace
  Font.Charset = DEFAULT_CHARSET
  Font.Color = clWindowText
  Font.Height = -11
  Font.Name = 'MS Sans Serif'
  Font.Style = []
  OldCreateOrder = False
  OnClose = FormClose
  OnCreate = FormCreate
  PixelsPerInch = 96
  TextHeight = 13
  object ListView1: TListView
    Left = 0
    Top = 0
    Width = 191
    Height = 335
    Align = alClient
    Columns = <
      item
        Caption = 'Name'
        Width = 60
      end
      item
        Caption = 'Race'
        Width = 40
      end
      item
        Caption = 'Game Directory'
        Width = 150
      end
      item
        AutoSize = True
        Caption = 'Host directory'
        WidthType = (
          -63)
      end>
    ColumnClick = False
    Constraints.MinHeight = 335
    Constraints.MinWidth = 191
    HideSelection = False
    TabOrder = 0
    ViewStyle = vsReport
    OnChange = ListView1Change
    OnSelectItem = ListView1SelectItem
  end
  object Panel1: TPanel
    Left = 191
    Top = 0
    Width = 230
    Height = 335
    Align = alRight
    BevelOuter = bvNone
    TabOrder = 1
    object Panel2: TPanel
      Left = 0
      Top = 0
      Width = 230
      Height = 335
      Align = alClient
      BevelOuter = bvNone
      TabOrder = 0
      object Button1: TButton
        Left = 112
        Top = 48
        Width = 113
        Height = 25
        Action = Run_Host
        Caption = 'Run Host + VPA'
        TabOrder = 0
      end
      object Button2: TButton
        Left = 112
        Top = 16
        Width = 113
        Height = 25
        Action = Run_Vpa
        TabOrder = 1
      end
      object Button4: TButton
        Left = 112
        Top = 80
        Width = 113
        Height = 25
        Action = Host_1
        Caption = 'Host next turn + VPA'
        TabOrder = 2
      end
      object Panel3: TPanel
        Left = 0
        Top = 108
        Width = 230
        Height = 227
        Align = alBottom
        BevelOuter = bvNone
        TabOrder = 3
        object GroupBox1: TGroupBox
          Left = 0
          Top = 0
          Width = 230
          Height = 185
          Caption = 'Game property'
          Enabled = False
          TabOrder = 0
          Visible = False
          object Label1: TLabel
            Left = 16
            Top = 24
            Width = 28
            Height = 13
            Caption = 'Name'
          end
          object Label2: TLabel
            Left = 16
            Top = 48
            Width = 52
            Height = 13
            Caption = 'Game data'
          end
          object Label3: TLabel
            Left = 16
            Top = 88
            Width = 53
            Height = 13
            Caption = 'Game Host'
          end
          object Label4: TLabel
            Left = 16
            Top = 144
            Width = 58
            Height = 13
            Caption = 'Default race'
          end
          object Game_Name: TEdit
            Left = 72
            Top = 24
            Width = 145
            Height = 21
            TabOrder = 0
            Text = 'Test'
            OnChange = Game_NameChange
          end
          object Game_Dir: TEdit
            Left = 16
            Top = 64
            Width = 177
            Height = 21
            TabOrder = 1
            Text = 'c:\winplan\plan1'
            OnChange = Game_DirChange
          end
          object Game_Host: TEdit
            Left = 16
            Top = 104
            Width = 177
            Height = 21
            TabOrder = 2
            Text = 'c:\winplan'
            OnChange = Game_HostChange
          end
          object Game_race: TComboBox
            Left = 152
            Top = 136
            Width = 65
            Height = 21
            ItemHeight = 13
            TabOrder = 3
            Text = '1'
            OnChange = Game_raceChange
            Items.Strings = (
              '1'
              '2'
              '3'
              '4'
              '5'
              '6'
              '7'
              '8'
              '9'
              '10'
              '11')
          end
          object BitBtn1: TBitBtn
            Left = 200
            Top = 64
            Width = 17
            Height = 17
            TabOrder = 4
            OnClick = BitBtn1Click
            Glyph.Data = {
              76040000424D7604000000000000360400002800000008000000080000000100
              08000000000040000000C40E0000C40E00000001000000000000000000008080
              8000000080000080800000800000808000008000000080008000408080004040
              0000FF80000080400000FF00400000408000FFFFFF00C0C0C0000000FF0000FF
              FF0000FF0000FFFF0000FF000000FF00FF0080FFFF0080FF0000FFFF8000FF80
              80008000FF004080FF0000107C00484B0300000000000000A000560000000000
              B400560098005600800056001700F7BF0300000000000000A00056009C008740
              3E00DF161F00000056000000FC0000000100000000000000180056006D00F7BF
              17000000000000001E00F5BF1E00F5BF000000000300000000000000A0000000
              F50000000000A6846400FFFF8700BA84F700DF16FF0087400000000087000000
              0000E084110003002D0000102A00B7172000874000000300BC0064855200B717
              010000000F00230002000B0000000002FC00A88587004A200A00020000000002
              1F00560000000F1223001F005600000000000000000000000000870F03000000
              000000000000870F1F005600FC00010000000000000000000000000003001101
              00000000B700E31002000B001F00560002000B00000000020100000000000000
              8700C4C0020000008700FC097C005600000000015C00F7BF00000001C900F7BF
              0C00C4C00200C4C0BF00B7299F001F00560094851700840000000C001D004B00
              36006400580003017C005600FF0000001500F8BFDC004150B7001F005600C4C0
              0200BF16200000000C0000001C00B717E600174900000000BF000C860C005334
              C4000200F200DB03B70000001F00560000008400C4000200E00020864700DF16
              00001F00560000008400FC09FC008400000000001F005600010000000200E6C4
              000006008C00DF16D900F7BF5F00000030005600670000004700F7BF84000000
              E8000000C400560070005600E500020101000000FC0000000000000084000000
              000000001F00560078005600E80000000000000000000000900056003B00F7BF
              FC00000084000000000000001F0056006F00C28667000000A40056002600F7BF
              01000000E5000201EC00F9BFB800F7BFE2000000340056006D00F7BF6F00C286
              00000000C200FF3D8700DC87BF004F065700000087000AFC6700BF1600003727
              4F000000FF0037274F0026877600DF160400000000000000670002011F005600
              0000000084000000760010000000E00F0000681100001C87DF0040110000E00F
              00002887DF003F01E200E00F010057016A00E94A3F006413570040110000E00F
              00006A8700005287000000000000010000000000EE00F7BF5F000000D400F7BF
              930000009C005600D8000E0074000000B80059009100F7BF000092095A006A40
              0000000092003A6492002602B6004D4F6F000100FA0000008700A88748001F05
              920000009E00CA8B46006A406A008706E40099133F009216A6000F0F0F0F0F0F
              0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F00000F00000F000000000F00000F
              00000F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F}
          end
          object BitBtn2: TBitBtn
            Left = 200
            Top = 104
            Width = 17
            Height = 17
            TabOrder = 5
            OnClick = BitBtn2Click
            Glyph.Data = {
              76040000424D7604000000000000360400002800000008000000080000000100
              08000000000040000000C40E0000C40E00000001000000000000000000008080
              8000000080000080800000800000808000008000000080008000408080004040
              0000FF80000080400000FF00400000408000FFFFFF00C0C0C0000000FF0000FF
              FF0000FF0000FFFF0000FF000000FF00FF0080FFFF0080FF0000FFFF8000FF80
              80008000FF004080FF0000107C00484B0300000000000000A000560000000000
              B400560098005600800056001700F7BF0300000000000000A00056009C008740
              3E00DF161F00000056000000FC0000000100000000000000180056006D00F7BF
              17000000000000001E00F5BF1E00F5BF000000000300000000000000A0000000
              F50000000000A6846400FFFF8700BA84F700DF16FF0087400000000087000000
              0000E084110003002D0000102A00B7172000874000000300BC0064855200B717
              010000000F00230002000B0000000002FC00A88587004A200A00020000000002
              1F00560000000F1223001F005600000000000000000000000000870F03000000
              000000000000870F1F005600FC00010000000000000000000000000003001101
              00000000B700E31002000B001F00560002000B00000000020100000000000000
              8700C4C0020000008700FC097C005600000000015C00F7BF00000001C900F7BF
              0C00C4C00200C4C0BF00B7299F001F00560094851700840000000C001D004B00
              36006400580003017C005600FF0000001500F8BFDC004150B7001F005600C4C0
              0200BF16200000000C0000001C00B717E600174900000000BF000C860C005334
              C4000200F200DB03B70000001F00560000008400C4000200E00020864700DF16
              00001F00560000008400FC09FC008400000000001F005600010000000200E6C4
              000006008C00DF16D900F7BF5F00000030005600670000004700F7BF84000000
              E8000000C400560070005600E500020101000000FC0000000000000084000000
              000000001F00560078005600E80000000000000000000000900056003B00F7BF
              FC00000084000000000000001F0056006F00C28667000000A40056002600F7BF
              01000000E5000201EC00F9BFB800F7BFE2000000340056006D00F7BF6F00C286
              00000000C200FF3D8700DC87BF004F065700000087000AFC6700BF1600003727
              4F000000FF0037274F0026877600DF160400000000000000670002011F005600
              0000000084000000760010000000E00F0000681100001C87DF0040110000E00F
              00002887DF003F01E200E00F010057016A00E94A3F006413570040110000E00F
              00006A8700005287000000000000010000000000EE00F7BF5F000000D400F7BF
              930000009C005600D8000E0074000000B80059009100F7BF000092095A006A40
              0000000092003A6492002602B6004D4F6F000100FA0000008700A88748001F05
              920000009E00CA8B46006A406A008706E40099133F009216A6000F0F0F0F0F0F
              0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F00000F00000F000000000F00000F
              00000F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F0F}
          end
          object Panel4: TPanel
            Left = 80
            Top = 200
            Width = 185
            Height = 41
            Caption = 'Panel4'
            TabOrder = 6
          end
        end
        object Panel5: TPanel
          Left = 0
          Top = 184
          Width = 230
          Height = 43
          Align = alBottom
          BevelOuter = bvNone
          Caption = 'Panel5'
          TabOrder = 1
          object ToolBar2: TToolBar
            Left = 17
            Top = 12
            Width = 192
            Height = 28
            Align = alNone
            ButtonHeight = 21
            ButtonWidth = 60
            Caption = 'ToolBar1'
            EdgeBorders = []
            Flat = True
            ShowCaptions = True
            TabOrder = 0
            object ToolButton6: TToolButton
              Left = 0
              Top = 0
              Action = New_Game
            end
            object ToolButton7: TToolButton
              Left = 60
              Top = 0
              Action = Del_Game
            end
            object ToolButton2: TToolButton
              Left = 120
              Top = 0
              Caption = 'Apply'
              Enabled = False
              ImageIndex = 0
              OnClick = ToolButton2Click
            end
          end
        end
      end
    end
  end
  object ActionList1: TActionList
    Left = 40
    Top = 32
    object Run_Host: TAction
      Caption = 'Run Host'
      OnExecute = Run_HostExecute
    end
    object Del_Game: TAction
      Caption = 'Delete'
      OnExecute = Del_GameExecute
    end
    object New_Game: TAction
      Caption = 'New Game'
      OnExecute = New_GameExecute
    end
    object Run_Vpa: TAction
      Caption = 'VPA'
      OnExecute = Run_VpaExecute
    end
    object Calk_PTScore: TAction
      Caption = 'PTScore'
    end
    object Host_1: TAction
      Caption = 'Host +1 turn'
      OnExecute = Host_1Execute
    end
    object Vpa_1: TAction
      Caption = 'Vpa +1'
    end
    object Vpa_2: TAction
      Caption = 'Vpa +2'
    end
  end
  object Host_run_menu: TPopupMenu
    Left = 8
    Top = 32
    object N1turn1: TMenuItem
      Action = Run_Host
      Default = True
    end
    object N2turn1: TMenuItem
      Action = Host_1
    end
  end
  object Vpa_menu: TPopupMenu
    Left = 72
    Top = 32
    object Currentturn1: TMenuItem
      Action = Run_Vpa
      Default = True
    end
    object Vpa1turn1: TMenuItem
      Action = Vpa_1
    end
    object Vpa2turn1: TMenuItem
      Action = Vpa_2
    end
  end
end
