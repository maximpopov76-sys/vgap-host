/********************************************************************
vpc_move.c   converted from vpcplay.bas
ship logic implemented mostly here
********************************************************************/

#include <stdio.h>
#include <stdlib.h>
#include <assert.h>
#include <time.h>
#include <ctype.h>
#include <math.h>
#include "vpc_play.h"





//everything above this is done or short-circuit done 5-26-95 5:40pm pst
void Eggs () {// Eggs
//long S=0 ;//AS LONG
int I=0 ;//AS LONG
//long distold=0 ;//AS LONG
long dx=0 ;//AS LONG
long dy=0 ;//AS LONG
//long d=0 ;//AS LONG
int nearM[6] ;//AS INTEGER
long nearD[6] ;//AS LONG
//int tempM;
//long tempD;
//long distold2=0 ;//AS LONG
//int fgP2,fgP,x,
int fgP,k,ks,r,c;//,in_my_dominion=0;
SHIPTYPE me;
PLANTYPE plan;
HULLSPEC hullv;
int oldxWay,oldyWay;

int drop_M, drop_D, drop_T, drop_N, drop_S, drop_col;
long drop_cash;


   printf( "Setting Eggs Way Points\n");
      for( I = 1 ; I<=500;I++){// 500

	 if(mapr[I-1]!=race) continue;
	 LShip( &me, I);
	 if(classlist[me.hull-1]!=EGG && classlist[me.hull-1]!=BIG_EGG) continue;

	 if(CHEAT_CLIP(1)) {
	      if(me.tbanks && me.torp<10 && CargoR(&me)) me.torp++;
	      if(me.bays && me.torp<10 && CargoR(&me)) me.torp++;
	 }
	 if( me.torp>=50 ) me.mission = LAY_MINES;//to avoid cylon jip

	 if(me.mission==TOW || me.mission==INTERCEPT) continue;
	 LHull( &hullv, me.hull );
	 //now we know were an egg ship
	 if(me.eng<6) me.mission = COLONIZE;

	 if(me.damage&&me.damage<30) {
	   GOHOME( &me, 0 );  //head home
	   SShip( &me, I );
	   continue;
	 }
	 if(me.damage>=30&&me.damage<60) {
	   me.mission = COLONIZE;
	   //continue mission and colonize on arrival
	 }

	 if(me.damage>=60) {
	   //scuttle cargo to prevent capture
	   me.eleT = 0;
	   me.eleD = 0;
	   me.eleS = 0;
	   //me.col = 0;
	   if(me.damage>80) me.eleM = 0;
	   me.mission = COLONIZE;
	 }

	       if( me.eleN < 50 || can_i_make_it(&me)==0 ) { LoadFuel(&me,I); }
	       //if(waypoint_eta(&me)>1&&me.warp) continue;
	       oldxWay = me.xWay;
	       oldyWay = me.yWay;

	       if( me.col==0 ) {  // bad does not handle small cargo
		  //if(INFO_CLIP(2)) printf("Lack of colonists aboard ship %d\n",I);

		  find_nearest_planets(&me,nearM,nearD,92);
		  //92 is egg find good planet to get pop from mode
		  c=6;
		  if( c >= 5 ) {
			r = random( 5 ) + 1;
			if( random(100) < 70 ) { r = 1 ;}
			if( r < 1 ) { r = 1;}
			if( r > 5 ) { r = 5;}
			assert(nearM[r-1]>=1 && nearM[r-1]<=500);
			dx = xPlanet[nearM[r-1]-1] - me.xShip;
			dy = yPlanet[nearM[r-1]-1] - me.yShip;
			while ( ABS(dx) > 160 || ABS(dy) > 160){
			  dx = dx * .8;
			  dy = dy * .8;
			}
			me.xWay = dx;
			me.yWay = dy;
			me.warp = me.eng;
			fgP = nearM[r-1] ;

			if(can_i_make_it(&me)==0) {
			  if(INFO_CLIP(4)) printf("I cant make it!\n");
			  //note this does not account for increased mass
			  //after picking up goods
			  LoadFuel(&me,I);
			  me.xWay = oldxWay;
			  me.yWay = oldyWay;
			  fgP = 0;
			}
		  } //If

		  if( fgP > 0 ) {
		     if(INFO_CLIP(3)) {
			printf("Gathering class %d ship ID %d from planet ID %d eta %d\n",
			classlist[me.hull-1],I,fgP,waypoint_eta(&me));
		     }
		     if( fgP && dx == 0 && dy == 0 && rPlanet[fgP-1] == race ) {
			//if(INFO_CLIP(3)) printf("first dropping\n");
			//planetSlot = fgP;
			LPlanet(&plan, fgP);
			//LHull( &hull, me.hull );
			drop_M = me.eleM;
			drop_D = me.eleD;
			drop_T = me.eleT;
			if(me.eleN>100) drop_N = 1;
			else drop_N = 0;
			drop_S = me.eleS;
			drop_col = me.col;
			drop_cash = me.cash;

			plan.eleM += drop_M;
			me.eleM -= drop_M;

			plan.eleD += drop_D;
			me.eleD -= drop_D;

			plan.eleT += drop_T;
			me.eleT -= drop_T;

			plan.eleN += drop_N;
			me.eleN -= drop_N;

			plan.eleS += drop_S;
			me.eleS -= drop_S;

			plan.money += drop_cash;
			me.cash -= drop_cash;

			plan.eleC += drop_col;
			me.col -= drop_col;

			//at starbase specific here
			if(rBase[fgP-1]==race && classlist[me.hull-1]==EGG) {
			  k = CargoR(&me);
			  ks = k * .2;//k is colonists ks is supplies
			  k = k - ks;
			  ks = MIN( ks, plan.eleS*2/3 );//anti jip
			  if(plan.eleS > ks && CargoR(&me)>=ks) {
			    plan.eleS -= ks;
			    me.eleS += ks;
			  }
			  k = MIN( k , plan.eleC / 4);//anti jip
			  if(plan.eleC > k * 3 && CargoR(&me)>=k) {
			    plan.eleC -= k;
			    me.col += k;
			  }
			  if(plan.money > k*20) {
			    me.cash += 10*k;
			  }
			  if(INFO_CLIP(3)) printf("egg pickup from base Col: %d  Sup: %d\n",
				me.col, me.eleS);
			} else if(rBase[fgP-1]==race
			  && classlist[me.hull-1]==BIG_EGG) {
			  //base in a box time must be SUPER TRANSPORT
			  //only take 400 clans so egg drop mode will drop
			  //everything as 400 < 2600/6 else materials
			  //will be scattered uselessly
			  assert(CargoR(&me)>=402+120+340+400+500);
			  if(plan.money > 1000 && plan.eleT > 502 && plan.eleD > 220
			     && plan.eleM > 440 && plan.eleC > 2000 && plan.eleS > 100
			     && (strategy_option & STRATEGY_BASE_EGGS)) {
			     me.cash += 1000; plan.money -= 1000;
			     while(me.cash < 9000 && plan.money > 10000) {
			       me.cash += 1000; plan.money -= 1000;
			     } //above is treasure ship
			     me.eleT += 502; plan.eleT -= 502;  //give 100 each metal
			     me.eleD += 220; plan.eleD -= 220;  //spare for base
			     me.eleM += 440; plan.eleM -= 440;  //so it can make
			     me.col += 400; plan.eleC -= 400;   //defences, ships etc
			     me.eleS += 100; plan.eleS -= 100;    //immediately
			     if(INFO_CLIP(2)) printf("Base In A Box (tm) set\n");
			  } else { //cant do base in a box, do pop move instead
			     if(plan.eleC > CargoR(&me)*2 ) {
			       plan.eleC -= CargoR(&me);
			       me.col += CargoR(&me);
			       if(INFO_CLIP(2)) printf("Mass Exodus set\n");
			     } else if(plan.eleC > CargoR(&me)/3 ) {
				if(INFO_CLIP(2)) printf("Exodus set\n");
				plan.eleC -= CargoR(&me)/3;
				me.col += CargoR(&me)/3;
			     } else {
				if(INFO_CLIP(2)) printf("low population!\n");
				if(INFO_CLIP(2)) printf("transport aborted\n");
			     }
			  }//end mass pop move
			}//end big egg at base

			if(rBase[fgP-1]==0) {
			  k = CargoR(&me);
			  ks = k * .2;
			  k = k - ks;
			  ks = MIN( ks,plan.eleS *2 /3);
			  if( plan.eleS > ks && CargoR(&me)>=ks ) {
			    me.eleS += ks;
			    plan.eleS = plan.eleS - ks ;
			  } //If
			  if( plan.money > ks * 6 ) {
			    me.cash += ks * 3;
			    plan.money = plan.money - ks * 3;
			  } //If
			  k = MIN( k, plan.eleC /2);
			  if( plan.eleC > k && CargoR(&me)>=k ) {
			    me.col += k;
			    plan.eleC = plan.eleC - k;
			  } //If
			  if(INFO_CLIP(3)) printf("egg pickup Col: %d Sup: %d\n",
				me.col, me.eleS);
			}
			//DEBUG_MACRO;
			SPlanet(&plan, fgP);
		     } //If
		  } //If
	       }
	       if(me.col) { //me colon < 10
		  //if(INFO_CLIP(2)) printf("plenty of colonists aboard ship %d\n",I);
		  //distold = 30000;
		  fgP = 0;

		  find_nearest_planets(&me,nearM,nearD,102);
		  //102 is egg find good planet to drop on mode
		  c=6;
		  if( c >= 5 ) {
			r = random( 5 ) + 1;
			if( random(100) < 80 ) { r = 1 ;}
			if( r < 1 ) { r = 1;}
			if( r > 5 ) { r = 5;}
			assert(nearM[r-1]>=1 && nearM[r-1]<=500);
			dx = xPlanet[nearM[r-1]-1] - me.xShip;
			dy = yPlanet[nearM[r-1]-1] - me.yShip;
			while ( ABS(dx) > 160 || ABS(dy) > 160){
			  dx = dx * .8;
			  dy = dy * .8;
			}
			me.xWay = dx;
			me.yWay = dy;
			me.warp = me.eng;
			fgP = nearM[r-1] ;

			if(can_i_make_it(&me)==0) {
			  if(INFO_CLIP(4)) printf("I cant make it!\n");
			  //note this does not account for increased mass
			  //after picking up goods
			  LoadFuel(&me,I);
			  me.xWay = oldxWay;
			  me.yWay = oldyWay;
			  fgP = 0;
			}
		  } //If


		  if( fgP > 0 ) {
		     if(INFO_CLIP(3)) {
			printf("Populating <ship ID %d> [clans %d sup %d] planet %d eta %d\n",
			  I,me.col,me.eleS,fgP,waypoint_eta(&me));
		     }
		     if( dx == 0 && dy == 0 && rPlanet[fgP-1] == race ) {
			//planetSlot = fgP;
			LPlanet(&plan, fgP);
			//how about spreading colonists more evenly among
			//various planets?
			if(me.col < MAX(20,hullv.cargo/6)) {
			  drop_M = me.eleM;
			  drop_D = me.eleD;
			  drop_T = me.eleT;
			  if(me.eleN>100) drop_N = 1;
			  else drop_N = 0;
			  drop_S = me.eleS;
			  drop_col = me.col;
			  drop_cash = me.cash;
			} else {
			  drop_M = me.eleM/3;
			  drop_D = me.eleD/3;
			  drop_T = me.eleT/3;
			  if(me.eleN>100) drop_N = 1;
			  else drop_N = 0;
			  drop_S = me.eleS/3;
			  drop_col = me.col/3;
			  drop_cash = me.cash/3;
			}

			plan.eleM += drop_M;
			me.eleM -= drop_M;

			plan.eleD += drop_D;
			me.eleD -= drop_D;

			plan.eleT += drop_T;
			me.eleT -= drop_T;

			plan.eleN += drop_N;
			me.eleN -= drop_N;

			plan.eleS += drop_S;
			me.eleS -= drop_S;

			plan.money += drop_cash;
			me.cash -= drop_cash;

			plan.eleC += drop_col;
			me.col -= drop_col;


			//DEBUG_MACRO;
			if(INFO_CLIP(3)) printf("dropping NOW\n");
			SPlanet(&plan, fgP);
		     } //If
		  }
	       } //If me.col > 0
	 if(me.damage>19) {
	    GOHOME(&me, 0); //note non reloading gohome used here
	 }
	 SShip(&me, I);
      }
} //EnD sUb


//everything above this is done or short-circuit done 5-26-95 6:02pm pst
void Explore () { //Explore
//long S ;//AS LONG
long I ;//AS LONG
//long ii ;//AS LONG
int nearM[6] ;//AS INTEGER
//int tempM;
long nearD[6] ;//AS LONG
//long tempD;
long dx ;//AS LONG
long dy ;//AS LONG
long d ;//AS LONG
int c,r;
SHIPTYPE me;
PLANTYPE plan;
HULLSPEC hull;
BASETYPE baseT;
int oldxWay,oldyWay;
int orbiting;

   printf( "Setting EX Way Points\n");
      for( I = 1 ; I<=500;I++){// 500    // check my ships
	 if(mapr[I-1]!=race) continue;


	    LShip( &me, I );
	    if(classlist[me.hull-1] != 1) continue;

	    if(me.eng<6) me.mission = COLONIZE;

	    some_ship_common_sense(&me);

	    if(me.damage) {
		GOHOME( &me, 0 );  //head home
		//eject cargo?
		me.eleT = 0;
		//me.col = 0;
		me.eleD = 0;
		me.eleS = 0;
		//keep molybdenum too valuable for eject unless shot bad
		if(me.damage>50) {
			me.eleM = 0;
			me.mission = COLONIZE;
		}
		SShip( &me, I );
		continue;
	    }

	    if( me.mission == LAY_MINES ) me.mission = EXPLORE;
	    if( me.torp>=50 ) me.mission = LAY_MINES;//to avoid cylon jip

	    if(CHEAT_CLIP(1)) {
	      if(me.tbanks && me.torp<10 && CargoR(&me)) me.torp++;
	      if(me.bays && me.torp<10 && CargoR(&me)) me.torp++;
	    }

	    if(waypoint_eta(&me)) continue; //go in straight lines faster

	    LHull( &hull, me.hull );


	    oldxWay = me.xWay;
	    oldyWay = me.yWay;

	    orbiting = get_orbit_planet(&me);

	    //if(waypoint_eta(&me)>1&&me.warp) continue;

	    if(orbiting) {   //am i in orbit?
			LPlanet(&plan, orbiting);
			//assert in orbit

			if( rPlanet[orbiting-1] == 0 ) {  //uninhabited world
			   if( me.eleN < hull.eleN/2 ) { //get fuel from uninhabs
			   //this bypasses host BAD BAD BAD forces save
			      d = hull.eleN - me.eleN;
			      if( plan.eleN < d ) { d = plan.eleN;}
			      me.eleN = me.eleN + d;
			      plan.eleN = plan.eleN - d;
			      SPlanet(&plan, orbiting);
			   } //If
			   abrain[orbiting-1] = ABRAIN_EXPLORED;
			} //ok to save planet in above seg

			if( rPlanet[orbiting-1] && rPlanet[orbiting-1] != race )
			   abrain[orbiting-1] = ABRAIN_ENEMY;

			if( rPlanet[orbiting-1] && rPlanet[orbiting-1] == race ) {
			   //My planet, I can do whatever I want with
			   //am i low on fuel maybe?? then load up!
			   if( me.eleN < hull.eleN/2 ) {
			      d = hull.eleN - me.eleN;
			      if( plan.eleN < d ) { d = plan.eleN;}
			      me.eleN = me.eleN + d;
			      plan.eleN = plan.eleN - d;
			      if(INFO_CLIP(4)) printf("gathering fuel\n");
			   }
			   //am i low on colonists maybe?? then load up!
			   if( CargoR(&me) >= 10 && plan.eleC>=100 ) {
				me.col += 10;
				plan.eleC -=10;
			   }
			   if( CargoR(&me) >= 20 && plan.eleS>=50 ) {
				me.eleS += 5;
				plan.eleS -= 5;
			   }
			   //am i low on money?  then load up!
			   if( me.cash<10 && plan.money>=50 ) {
				me.cash += 10;
				plan.money -=10;
			   }
			   if( plan.money >= 30000 ) { //money ship
				me.cash += 1000;
				plan.money -= 1000;
			   }
			   //is planet low on money? then load it!
			   if( me.cash>20 && plan.money<10 ) {
				me.cash -= 10;
				plan.money +=10;
			   }
			   if( me.cash>1000 && plan.money<10000 ) {
				me.cash -= 1000;
				plan.money += 1000;
			   }
			   //is planet low on colonists? then load it!
			   if( me.col>1 && plan.eleC<10 ) {
				me.col -= 1;
				plan.eleC +=1;
			   }
			   //is planet low on supplies? then load it!
			   if( me.eleS>1 && plan.eleS<1 ) {
				me.eleS -= 1;
				plan.eleS += 1;
			   }
			   //am i carrying metals? then unload all!
			   if( me.eleT || me.eleD || me.eleM ) {
			     //i dont want em, let some freighter do this shit
			     plan.eleT += me.eleT ; me.eleT = 0;
			     plan.eleD += me.eleD ; me.eleD = 0;
			     plan.eleM += me.eleM ; me.eleM = 0;
			   }
			   //now for torps fix
			   //am i at a base?
			   if(rBase[orbiting-1]==race) {
			      LBase(&baseT, orbiting);
			      if((me.tbanks) && (CargoR(&me)>=10)
				&& (me.torp<30) && (baseT.techT>=me.tube)) {
				//minor bug, tech 3 base can replenish tech4
				  if(CHEAT_CLIP(2))
				    me.torp += 10;
			      }
			      if((me.bays) && (CargoR(&me)>=10)
				&& (me.torp<30) ) {
				  if(CHEAT_CLIP(2))
				    me.torp += 10;
			      }
			      //SBase(&baseT, orbiting);   never need to save base
			   }
			   //DEBUG_MACRO;
			   SPlanet(&plan, orbiting); //do stuff above
			} //ok to save planet in above seg MY PLANET
			pbrain[orbiting-1] = PCheck(&plan); //calculate value
	    } //if orbiting


//MODULE CHOOSE DESTINATION BEGIN
	       if(me.col) find_nearest_planets(&me,nearM,nearD,1);
	       else find_nearest_planets(&me,nearM,nearD,2); //egg pickup mode

	       c=6;
	       if( c >= 2 ) {
		  r = random( c ) + 1;
		  if( random(100) < 80 ) { r = 1;} //closest
		  r=MAX(1,MIN(6,r));
		  dx = xPlanet[nearM[r-1]-1] - me.xShip;
		  dy = yPlanet[nearM[r-1]-1] - me.yShip;
		  while ( ABS(dx) > 160 || ABS(dy) > 160){
		    dx = dx * .9;
		    dy = dy * .9;
		  }
		  me.xWay = dx;
		  me.yWay = dy;
		  me.warp = me.eng;
		  if(INFO_CLIP(3)) {
		    printf("Exploring <ship %d> planet ID %d eta %d\n",
		      me.ID,nearM[r-1],waypoint_eta(&me));
		  }
		  if(can_i_make_it(&me)==0) {
			  if(INFO_CLIP(4)) printf("I cant make it!\n");
			  //note this does not account for increased mass
			  //after picking up goods
			  LoadFuel(&me,me.ID);
			  me.xWay = oldxWay;
			  me.yWay = oldyWay;
		  }
	       } //If c>=2
//MODULE CHOOSE DESTINATION END

	       me.warp = MAX(0,MIN(9,me.eng)); // explore leisurely

	       if(me.damage>19) {
		 GOHOME(&me, 0); //note non reloading gohome used here
	       }

	       SShip( &me, I );
      } //NEXT I
} //EnD sUb


#define MAX_HELPED    10

void Refuel() { //Refuel     translated completely
//long x1 ;//AS LONG
//long size ;//AS LONG
//long S ;//AS LONG
long I ;//AS LONG
//long ii ;//AS LONG
long dx ;//AS LONG
long dy ;//AS LONG
long d ;//AS LONG
long fgD ;//AS LONG
int fghelp[MAX_HELPED] ;//AS INTEGER  //these appear to be stuck ships -Miikka
int c,fgtank,v,z,maxyou,maxme,sw,tfuel;
//int extra_fuel;
SHIPTYPE local_me;
SHIPTYPE local_you;
HULLSPEC hull;
int oldxWay,oldyWay;

   for( I = 1; I<=MAX_HELPED;I++){ // 6
      fghelp[I-1] = 0;
   } //NEXT I

   c = 1;
   printf( "Setting Refueler Way Points\n");
// scan for stuck ships to help out (computer is a fool for web mines)
      for( I = 1 ; I<=500;I++){// 500
	 if( mapr[I-1] == race ) {
	    LShip(&local_me, I);
	    //maybe not if hes in a web mine or mine field?
	    if(in_a_minefield[I-1]) {
	      if(random(100)<98) continue;  //still slight chance
	    }


	    if( local_me.eleN == 0 && c <= MAX_HELPED ) { //should check if can make land
	       fghelp[c-1] = I;
	       c = c + 1;
	    } //If
	 } //If
      } //NEXT I
#ifdef DEBUG
   if(INFO_CLIP(3)&&c>1) printf("Found %d guys that need help\n",c-1);
#endif

   for( c = 1 ; c<=MAX_HELPED; c++){// 6
      if( fghelp[c-1] > 0 ) {
	 fgD = 30000L;
	 fgtank = 0;        // this is ID of ship that is tanker???
	 LShip(&local_you, fghelp[c-1]);

	    for( I = 1 ; I<=500;I++){//   look for assistance
	       if( mapr[I-1] == race ) {
		  //shipSlot = I;
		  LShip(&local_me, I);
		  //onlyn use neutronic fuel carriers also explorers and eggs
		  if(are_you_worthy_of_me(&local_me,&local_you)==0) continue;
		  if((classlist[local_me.hull-1]==FUEL_CARRIER
		      ||classlist[local_me.hull-1]==EXPLORER
		      ||classlist[local_me.hull-1]==EGG
		      ||classlist[local_me.hull-1]==BIG_EGG)
		     && local_me.damage==0&&local_me.eng>=3&&local_me.eleN>100 ) {
		     dx = mapx[I-1] - mapx[fghelp[c-1]-1];
		     dy = mapy[I-1] - mapy[fghelp[c-1]-1];
		     d = ABS(dx) + ABS(dy);
		     if( d < fgD ) {
			fgD = d;
			fgtank = I;
		     } //If
		  } //If
	       } //If
	    } //NEXT I
#ifdef DEBUG
   if(INFO_CLIP(4)&&fgtank) printf("Found a sucker to fill me up ID=%d\n",fgtank);
#endif
	 if( fgtank > 0 ) {
	    //shipSlot = fgtank;
	    LShip(&local_me,fgtank);
	    dx = mapx[fghelp[c-1]-1] - local_me.xShip;
	    dy = mapy[fghelp[c-1]-1] - local_me.yShip;
	    while ( ABS(dx) > 160 || ABS(dy) > 160){
	      dx = dx * .8 ;
	      dy = dy * .8;
	    }
	    oldxWay = local_me.xWay;
	    oldyWay = local_me.yWay;
	    local_me.xWay = dx;
	    local_me.yWay = dy;
	    local_me.warp = local_me.eng;
	    LoadFuel(&local_me, fgtank);// standard cheating if at distance
	    if(can_i_make_it(&local_me)==0) {
			  if(INFO_CLIP(4)) printf("I cant make it!\n");
			  //note this does not account for increased mass
			  //after picking up goods
			  LoadFuel(&local_me,fgtank);
			  local_me.xWay = oldxWay;
			  local_me.yWay = oldyWay;
	    }
	    SShip(&local_me, fgtank);
	 } //If
      } //If
   } //NEXT c
   if(CLIP_INFO(4)) printf("Sharing local fuel\n");
   // if two ships are at same coordinate they equally share fuel
   // this is ok, no cheating here but shouldnt bypass host transfer
   for( v = 1 ; v<=499; v++){// 499    v's count through local me
      if( mapr[v-1] != race) continue; // speed up Miikka
      for( z = v + 1 ; z<=500; z++){// z's count through local you
	 if( mapr[z-1] != race) continue; // speed up Miikka
	 if( mapx[z-1] != mapx[v-1]) continue;
	 if( mapy[z-1] != mapy[z-1]) continue;

	 assert( mapr[v-1] == race );
	 assert( mapr[z-1] == race );

		     LShip(&local_you,v);
		     if(local_you.hull==104 && local_you.eleN==5) continue;
		      //refineries dont share at 5 (base orbit value)
		     if(local_you.hull==105 && local_you.eleN==5) continue;
		      //merlins dont share at 5 (base orbit value)

		     LHull(&hull, local_you.hull );
		     maxyou = hull.eleN;

		     LShip(&local_me,z);
		     if(local_me.hull==104 && local_me.eleN==5) continue;
		      //refineries dont share when at 5 (thats orbit value)
		     if(local_me.hull==105 && local_me.eleN==5) continue;
		      //refineries dont share when at 5 (thats orbit value)

		     LHull( &hull, local_me.hull );
		     maxme = hull.eleN;
//this bypasses transfer system built into host (BAD)

		     tfuel = local_me.eleN + local_you.eleN; //sums them up
		     local_me.eleN = 0;       //zeroes our tanks
		     local_you.eleN = 0;      // zeroes us up

		     //here is some speedup code Miikka
		     local_me.eleN = MIN( maxme, tfuel / 2 );
		     local_you.eleN = MIN( maxyou, tfuel / 2 );
		     tfuel -= local_me.eleN;
		     tfuel -= local_you.eleN;


		     while (tfuel>0) {
			sw = tfuel % 2; //my modification % 2
			//smarter than old code which had counter too!!!
			//if(sw > 1) { sw = 0;}   //sw is switcher

			tfuel -= 1;

			switch(sw) {
			case 0:
			   if( local_me.eleN < maxme ) {
			      local_me.eleN = local_me.eleN + 1;
			   } else if( local_you.eleN < maxyou ) {
			      local_you.eleN = local_you.eleN + 1;
			   } //If
			   break;
			case 1:
			   if( local_you.eleN < maxyou ) {
			      local_you.eleN = local_you.eleN + 1;
			   } else if( local_me.eleN < maxme ) {
			      local_me.eleN = local_me.eleN + 1;
			   } //If
			   break;
			default:
			   printf("bad switch\n");
			   exit(2);
			   break;
			}
		     }
		     assert(local_me.ID==z);
		     assert(local_you.ID==v);
		     SShip(&local_me, z);
		     SShip(&local_you, v);
      } //NEXT z
      if(CLIP_INFO(5)) printf("Finished swapping fuel\n");
   } //NEXT v
} //EnD sUb


int am_i_low_on_torps(SHIPTYPE *me)    //i.e. need to return for more
{
  HULLSPEC hull;

  assert(me);
  LHull(&hull, me->hull);

  if(me->bays) {
	if( me->torp>=MIN(me->bays*3 + hull.tech*3,hull.cargo)) {
		return(0);
	} else {
		return(1);
	}
  }
  if(me->tbanks) {
	if(me->torp >= MIN(me->tbanks*2 + hull.tech*2,hull.cargo)) {
		return(0);
	} else {
		return(1);
	}
  }

  return(0);
}



int am_i_loaded_with_torps(SHIPTYPE *me) //have more than i need can minelay
{
  HULLSPEC hull;

  assert(me);
  LHull(&hull, me->hull);


  if(am_i_a_spider_weaver(me) && CargoR(me)) return(0); //only when full
  if(am_i_robot_cats_paw(me) && CargoR(me)) return(0); // only when full

  if(me->bays) {
	if( me->torp>=MIN(me->bays*5 + hull.tech*5,hull.cargo)) {
		return(1);
	} else {
		return(0);
	}
  }
  if(me->tbanks) {
	if(me->torp >= MIN(me->tbanks*5 + hull.tech*5,hull.cargo)) {
		return(1);
	} else {
		return(0);
	}
  }

  return(0);
}

int am_i_ok_on_torps(SHIPTYPE *me)  //ok can keep attacking
{
  assert(me);
  if(am_i_low_on_torps(me)) return(0);
  return(1);
}


int beam_minerals_home(SHIPTYPE *me)   //borg micro cheat done here
{ //if borg has minerals aboard it will beam them home to nearest
  //starbase directly so borg can mine with cubes (wicked interpretation)
  int fgBase,fgBD,ii;
  long d,dx,dy;
  PLANTYPE BaseBall;

  if(cheat_with_borg==0) return(-1);  //error ocurred

  if(INFO_CLIP(3)) printf("beaming minerals\n");
  //find nearest starbase or best planet
   fgBase = 0;
   fgBD = 30000;
   for( ii = 1 ; ii<=500;ii++){// 500
      if( rBase[ii-1] == race && rPlanet[ii-1]==race ) {
	 dx = xPlanet[ii-1] - me->xShip;
	 dy = yPlanet[ii-1] - me->yShip;
	 d = ABS(dx)+ABS(dy);//SQR(dx ^ 2 + dy ^ 2);
	 if( d < fgBD ) {
	    fgBD = d;
	    fgBase = ii;
	 } //If
      } //If
   } //NEXT ii
  //beam onboard minerals directly there from cube
  if(fgBase==0) return(0); //no base found

  LPlanet( &BaseBall , fgBase );
  BaseBall.eleT += me->eleT;   me->eleT = 0;
  BaseBall.eleD += me->eleD;   me->eleD = 0;
  BaseBall.eleM += me->eleM;   me->eleM = 0;
  //dont do supplies unless over 100?
  if(me->eleS > 100) {
    BaseBall.eleS += me->eleS - 100; me->eleS = 100;
  }
  //how about over 100 colonists?
  if(me->col > 100) {
    BaseBall.eleC += me->col - 100; me->col = 100;
  }


  SPlanet( &BaseBall , fgBase );
  return(1);
}


//now also handles retreival services if you are a warship
//returning for repairs or refit use warship_flag else it
//assumes you are coming back for other reasons (like tugging along
//captured ships etc)
int GOHOME(SHIPTYPE *me, int warship_flag)
{
   int fgBase, fgBD;
   int ii;
   long d;
   int dx,dy;
   int loaded_torps=0;
   //SHIPTYPE me;
   HULLSPEC hullv;
   int oldxWay,oldyWay;

   assert(me);
   LHull(&hullv, me->hull);
   oldxWay = me->xWay; oldyWay = me->yWay;

   if(warship_flag) {
     if(me->mission==TOW || me->mission==INTERCEPT) return(0);
     me->mission = KILL;
   }

   fgBase = 0;
   fgBD = 30000;
   for( ii = 1 ; ii<=500;ii++){// 500
      if( rBase[ii-1] == race ) {
	 dx = xPlanet[ii-1] - me->xShip;
	 dy = yPlanet[ii-1] - me->yShip;
	 d = ABS(dx)+ABS(dy);//SQR(dx ^ 2 + dy ^ 2);
	 if( d < fgBD ) {
	    fgBD = d;
	    fgBase = ii;
	 } //If
      } //If
   } //NEXT ii
   //fgBase is closest base
   if( fgBase > 0 ) {
      assert(rBase[fgBase-1] == race);

      dx = xPlanet[fgBase-1] - me->xShip;
      dy = yPlanet[fgBase-1] - me->yShip;

      while ( ABS(dx) > 160 || ABS(dy) > 160){
	 dx = dx * .8;
	 dy = dy * .8;
      }
      me->xWay = dx;
      me->yWay = dy;
      me->warp = me->eng;
      if(can_i_make_it(me)==0) {
	  if(INFO_CLIP(4)) printf("I cant make it!\n");
	  //maybe cut towed ship (if any) in emergency?
	  LoadFuel(me,me->ID);
	  me->xWay = oldxWay;
	  me->yWay = oldyWay;
      }


if(warship_flag) {


      loaded_torps = 0;

      if( ABS(dx) <= 0 && ABS(dy) <= 0 ) {   // has to be in orbit
	  loaded_torps+=LoadMeUpBaby(me, fgBase);
      }


      if((me->bays + me->tbanks) == 0)
      if(INFO_CLIP(3)) {
	printf("Refit [%s] %d to <base %d> dam: %d eta: %d\n",
	hullv.nm, me->ID, fgBase, me->damage, waypoint_eta(me) );
      }

      if(me->bays + me->tbanks)
      if(INFO_CLIP(3)) {
	if(me->damage) {
	  printf("Refit [%s] %d --> %d <%s %d> dam: %d eta %d\n",
	    hullv.nm, me->ID, fgBase, me->bays?"ft":"tp", me->torp,me->damage,
	    waypoint_eta(me));
	} else {
	  printf("Refit [%s] %d to <base %d> <%s %d> eta: %d\n",
	    hullv.nm, me->ID, fgBase, me->bays?"ftrs":"torp", me->torp,waypoint_eta(me));
	}
      }
      if(loaded_torps&&INFO_CLIP(3)) printf("<added %d torps/ftrs>\n",loaded_torps);
} //end of warship_flag

   } else {//If
      //no home base found, ooh shit!   sit tite baby!
      //maybe head for nearest friendly planet.  if none
      //and i have colonist head for nearest neutral.
      //if none head for nearest enemy and attack
      me->xWay = 0;
      me->yWay = 0;
   }
   return(1);//RETURN
}

int LoadMeUpBaby(SHIPTYPE *me, int fgBase)
{
   PLANTYPE plan;
   TORPSPEC torpv;
   BASETYPE base;
   long min_money;
   int loaded_torps=0;
   int max_tech;

   assert(me);
   assert(fgBase<=500&&fgBase>=1);
   assert(rBase[fgBase-1]);

   LPlanet(&plan, fgBase);
   LBase(&base, fgBase);

   if(CHEAT_CLIP(3)) {
     if( me->tbanks && am_i_low_on_torps(me) ) {  // does not check if base tech good enough
	   //DEBUG_MACRO;
		if (me->tube > 10) me->tube = 10;
		LTorp( &torpv, me->tube );
		while ( am_i_loaded_with_torps(me)==0 && plan.money >= torpv.cost && plan.eleM && plan.eleT && plan.eleD && CargoR(me) ){
		plan.money = plan.money - torpv.cost;
		plan.eleM = plan.eleM - 1;
		plan.eleD = plan.eleD - 1;
		plan.eleT = plan.eleT - 1;

		total_eleD_consumption++;
		total_eleM_consumption++;
		total_eleT_consumption++;
		total_cash_consumption += torpv.cost;

		me->torp = me->torp + 1;
		loaded_torps++;
	   }
     } //If
   } else {
     printf("NON CHEATING TORP LOADING NOT READY!!!!\n");
   }
   if( me->bays && am_i_low_on_torps(me) ) {   // fighters
      min_money = 10000;
      max_tech = 10;
      if(lowtech) max_tech = 6;
      if(strategy_option & STRATEGY_MILITARIST) min_money *= .7;
      if(strategy_option & STRATEGY_ECONOMIST) min_money *= 1.5;

      if(base.techH<max_tech || base.techE<max_tech || base.techT<max_tech || base.techW<max_tech) {
	if(strategy_option & STRATEGY_SCIENTIST) min_money *= 2.5;//want tech
      }

      if(base.defense<150||base.storeF<20) {
	if(strategy_option & STRATEGY_DEFENSIVE) min_money *= 2.5;//defend 1st
      } else {
	if(strategy_option & STRATEGY_DEFENSIVE) min_money *= .7;
      }

      if(strategy_option & STRATEGY_AGGRESSIVE) min_money *= .7;

      if(race==RACE_EMP) min_money *= 2.5;
      //empire gets free already dont waste $$$


      if( plan.money >= min_money ) { // fighters in base 1st conserve eleS
	 DEBUG_MACRO;
	 while ( am_i_loaded_with_torps(me)==0 && plan.money >= 100 && plan.eleT >= 3 && plan.eleM >= 2 && CargoR(me) ){
	    plan.money = plan.money - 100;
	    plan.eleM = plan.eleM - 2;
	    plan.eleT = plan.eleT - 3;

	    total_eleM_consumption += 2;
	    total_eleT_consumption += 3;
	    total_cash_consumption += 100;

	    me->torp = me->torp + 1;
	    loaded_torps++;
	 }
      } //If

      if( race == 9 || race == 10 || race == 11 ) { //in space
	 //DEBUG_MACRO;
	 //desired_torps = MAX(desired_torps, (plan.eleS/5) );
	 while ( am_i_loaded_with_torps(me)==0 && plan.eleS >= 5 && plan.eleT >= 3 && plan.eleM >= 2 && CargoR(me) ){
	    plan.eleS = plan.eleS - 5;
	    plan.eleM = plan.eleM - 2;
	    plan.eleT = plan.eleT - 3;

	    total_eleM_consumption += 2;
	    total_eleT_consumption += 3;
	    total_eleS_consumption += 5;

	    me->torp = me->torp + 1;
	    loaded_torps++;
	 }
      }

   } //If
   SPlanet(&plan, fgBase);
   return(loaded_torps);//RETURN
}



int should_i_mine_sweep(SHIPTYPE *me)
{
   long sweep_rate;
   int probability;

   if(me->eleN==0) return(0);
   if(me->weapon==0) return(0);

   probability = random(100) + 1;
   if(in_a_minefield[me->ID-1]) { //im in an enemy minefield!

     //if too poor/small beam weapons abandon the attempt
     sweep_rate = me->wbanks * me->weapon * me->weapon; //approximately
     if(zmine[in_a_minefield[me->ID-1]-1]>20 * sweep_rate) return(0);

     if(probability > 8) return(1); //92% chance of minesweeping
   }
   if(probability>97) return(1); // scan for minefields even if not inside
   return(0);
}


int am_i_borg_cube(SHIPTYPE *me)
{
   assert(me);

   if(race!=RACE_BOR) return(0); //only borg version of these ships work

   if(me->hull == 52) return(1); //biocide
   if(me->hull == 53) return(1); //annihilation

   return(0);
}


int am_i_battlestar(SHIPTYPE *me)
{
   assert(me);

   if(race!=RACE_COL) return(0); //only colonial version of this ship works

   if(me->hull == 99) return(1); //battlestar
   //printf("fix am_i_battlestar\n");

   return(0);
}


int am_i_a_spider_weaver(SHIPTYPE *me)
{
   assert(me);

   if(race!=RACE_CRY) return(0); //only crystal version of this ship works
   if(me->hull==66) return(1);//opal torpedo boat

   return(0);
}


int am_i_robot_cats_paw(SHIPTYPE *me)
{
   assert(me);

   if(race!=RACE_CYL) return(0); //only cylon version of this ship works
   if(me->hull==81) return(1);//cats paw destroyer

   return(0);
}

int am_i_lizard_cruiser(SHIPTYPE *me)
{
   assert(me);

   if(race!=RACE_LIZ) return(0); //only lizard version of this ship works
   if(me->hull==22) return(1);//lizard cruiser

   return(0);
}

int am_i_fighter_pod(SHIPTYPE *me)
{
   assert(me);

   if(race!=RACE_EMP) return(0); //only empire version of this ship works
   if(me->hull==76) return(1);//super star carrier

   return(0);
}


int am_i_close_to_an_enemy_planet(SHIPTYPE *me)
{
   int I;
   int result=0;
   int dx,dy,d;
   //i.e. will it be in my web?
   assert(me);


   for(I=1;I<=500;I++) {
     if(rPlanet[I-1]==0 || rPlanet[I-1]==race) continue;
     dx=xPlanet[I-1]-me->xShip;
     dy=yPlanet[I-1]-me->yShip;
     d=ABS(dx) + ABS(dy);
     if(race==RACE_CYL) d = d/2; //effective distance is half since 4x bonus

     if(d<SQR(me->torp*(me->tube-1)*(me->tube-1))) result=I;
   }
   if(result&&INFO_CLIP(4)) printf("near enemy planet %d\n",result);
   return(result);
}

int am_i_close_to_an_enemy_ship(SHIPTYPE *me)
{
   int I;
   int result=0;
   int dx,dy,d;
   //i.e. will it be in my web?
   assert(me);

   for(I=1;I<=500;I++) {
     if(mapr[I-1]==0 || mapr[I-1]==race) continue;
     dx=mapx[I-1]-me->xShip;
     dy=mapy[I-1]-me->yShip;
     d=ABS(dx)+ABS(dy);
     if(race==RACE_CYL) d = d/2; //effective distance is half since 4x bonus

     if(d<SQR(me->torp*(me->tube-1)*(me->tube-1))) result=I;
   }
   if(result&&INFO_CLIP(4)) printf("near enemy ship %d\n",result);
   return(result);
}


int should_i_lay_mines(SHIPTYPE *me)
{
   int probability;
   int result;

   if(me->eleN==0) return(0);
   if(me->tbanks==0 || me->torp==0) return(0);

   probability = random(100) + 1;

   result=0;

   if(race==RACE_CRY) { //tholians all 1 tube ships
     if(me->tbanks==1 && me->torp && me->tube>=6) {

       //enemy ships in range
       if(probability>10 && am_i_close_to_an_enemy_ship(me)) result = 1;

       //check for spider weaver craft, they have 50% chance of laying
       if(probability>50 && am_i_a_spider_weaver(me)) result=1;

       //check for enemy planets
       if(probability>10 && am_i_close_to_an_enemy_planet(me)) result = 1;

       //maybe check for gridpoints for spider weavers

       //maybe check for mine merge
     }
   }

   if(race==RACE_CYL) {
     if(me->tbanks && me->tbanks<3 && me->torp && me->tube>=6) {
       if(probability>10 && am_i_close_to_an_enemy_planet(me)) result = 1;
       if(probability>50 && am_i_robot_cats_paw(me)) result = 1;
     }
   }

   if(am_i_loaded_with_torps(me)) {
     if(strategy_option & STRATEGY_DEFENSIVE) {
       if(probability > 90) result = 1;  //90% chance not minelaying
     } else {
       if(probability > 95) result = 1;  //95% chance not minelaying
     }
   }

   if(result==1 && am_i_in_a_friendly_minefield(me->ID)) {
     if(zmine[am_i_in_a_friendly_minefield(me->ID)-1]<400) {
       if(INFO_CLIP(4)) printf("minefield needs refresh\n");
       result=1;    //running low better refresh
     } else {
       if(INFO_CLIP(4)) printf("minefield is large already\n");
       result=0;    //cancel already plenty of mines
     }
   }
   //if inside large minefield abandon minelaying?
   return(result);
}


void find_war_destiny(SHIPTYPE *me, int type_of_destiny)
{
   int c=0;//ii=0,c=0;
   int r,dy,dx;
   int nearM[6] ;//AS INTEGER
   long nearD[6] ;//AS LONG
   int oldxWay,oldyWay;

   assert(me);

   if(me->eng<=4) return; //sentinel doesnt move

   oldxWay=me->xWay;
   oldyWay=me->yWay;

   me->mission = KILL;

      find_nearest_planets(me, nearM, nearD, type_of_destiny);
      c=6;
      if( c > 0 ) {
	 if( c >= 5 ) {
	    r = random( 5 ) + 1;
	    if( r < 1 ) { r = 1;}
	    if( r > 5 ) { r = 5;}
	 } else {
	    r = 1;  //=c target farthest enemy planet??? changed to nearest
	 } //If
	 dx = xPlanet[nearM[r-1]-1] - me->xShip;
	 dy = yPlanet[nearM[r-1]-1] - me->yShip;
	 while ( ABS(dx) > 160 || ABS(dy) > 160){
	   dx = dx * .8;
	   dy = dy * .8;
	 }
	 me->xWay = dx;
	 me->yWay = dy;
	 if(type_of_destiny==74||type_of_destiny==75) {
	   //crystal or robot special ship will not attack
	   //enemy planets, only fly right next to them
	   me->xWay += random(21) - 10;
	   me->yWay += random(21) - 10;
	 }
	 me->warp = me->eng;
	 if(INFO_CLIP(3)) {
	   if(me->bays + me->tbanks) {
	    printf("War [%s] ID %d <%s %d> <%d beam %d> plan %d\n",
	    me->nm, me->ID, me->bays?"fgtrs":"torps", me->torp,
	    me->wbanks, me->weapon, nearM[r-1]);
	   } else {
	    printf("War [%s] ID %d <%d beam %d> plan %d eta %d\n",
	    me->nm, me->ID, me->wbanks, me->weapon, nearM[r-1], waypoint_eta(me));
	   }
	 }

	 if(can_i_make_it(me)==0) {
	   if(INFO_CLIP(4)) printf("I cant make it!\n");
	   LoadFuel(me,me->ID);
	   me->xWay = oldxWay;
	   me->yWay = oldyWay;
	 }

      } //If c>0
}


void do_mine_laying(SHIPTYPE *me)
{
      assert(me);

      me->mission = LAY_MINES;    // minedrop 3
      if(INFO_CLIP(3)) {
	printf("Laying mines with %s ship ID %d <%d torp lvl %d>\n",
	me->nm, me->ID, me->torp, me->tube);
      }
}

void do_mine_sweeping(SHIPTYPE *me)
{
	  assert(me);

	  me->mission = MINE_SWEEP; // minesweep 2
	  if(INFO_CLIP(3)) {
	    printf("Minesweeping with %s ship ID %d <%d beam %d>\n",
	    me->nm,me->ID, me->wbanks, me->weapon);
	  }
	  //me->xWay = 0;  //stop to prevent accidents
	  //me->yWay = 0;  //stop to prevent accidents
	  //me->warp = 0;  //make enemy think im drained
}


void GOWAR(SHIPTYPE *me, int war_mode)
{

   int normal_attack=1;
   int mine_sweep=0;
   int lay_mines=0;


   assert(me);
   if(me->mission==TOW || me->mission==INTERCEPT) return;

   me->mission = KILL;

   //crystal special ships are handled automatically already with this
   //function...
   if(should_i_lay_mines(me)==1) {
	normal_attack=0;
	lay_mines=1;
	mine_sweep=0;
   }
   if(should_i_mine_sweep(me)==1) {
	normal_attack=0;
	mine_sweep=1;
	lay_mines=0;
   }
   if(war_mode==104 || war_mode==124) {  //lizard special ship
     normal_attack=1;
     mine_sweep=0;
     lay_mines=0;
   }


   if(normal_attack) find_war_destiny(me,war_mode);
   if(mine_sweep) do_mine_sweeping(me);
   if(lay_mines) do_mine_laying(me);

   return;//RETURN
}


//common sense type routines NOT FOR FREIGHTERS OR SUPER TRANSPORT TYPES
//anything except eggs and big eggs ok
void some_ship_common_sense(SHIPTYPE *me)
{
  int orbiting;
  PLANTYPE ball;

  assert(me);
  me->warp = me->eng;

  assert(classlist[me->hull-1]!=EGG);
  assert(classlist[me->hull-1]!=BIG_EGG);


  orbiting = get_orbit_planet(me);
  if(orbiting && (me->hull == 104 || me->hull==105)) {
    //dont load fuel with alchemies in orbit
  } else {
    if( 2*me->eleN < FuelR(me) || can_i_make_it(me)==0 ) LoadFuel(me,me->ID);
  }

  if(orbiting && rPlanet[orbiting-1]==0) {  //neutral planet
			LPlanet(&ball,orbiting);
			//check if ok to just take this
			if(me->col) {
				me->unCol=1;
				if(ball.native) {
				  if(me->col>2) me->unCol = 2;

				  if(ball.species==5) { //amorphous
				    if(me->col>6) {
					me->unCol = 6; //take it
				    } else {
					me->unCol = 1;
				    }
				  }

				}

				me->unplanet = orbiting;
			}
			if(me->eleS) {
			    me->unS = 1;
			    me->unplanet = orbiting;
			}
			//SPlanet(&ball,orbiting);

  } else if(orbiting && rPlanet[orbiting-1]==race) { //friendly planet
			LPlanet(&ball,orbiting);

			if(am_i_lizard_cruiser(me)) {
			  //lizard ground attack ship
			  if(CargoR(me) && CargoR(me)<ball.eleC*2) {
			    ball.eleC -= CargoR(me);
			    me->col += CargoR(me);
			    if(INFO_CLIP(4)) printf("filling lizard attack craft\n");
			  }
			}
			if(ball.eleC>1 && me->col<5 && CargoR(me)>=1) {
			  me->col++;
			  ball.eleC--;
			  if(INFO_CLIP(4)) printf("getting colonist\n");
			  SPlanet(&ball,orbiting);
			}
			if(ball.eleS>1 && me->eleS<5 && CargoR(me)>=5) {
			  me->eleS++;
			  ball.eleS--;
			  if(INFO_CLIP(4)) printf("getting supply\n");
			  SPlanet(&ball,orbiting);
			}

			if(me->hull!=105)
			if(me->eleT || me->eleD || me->eleM) {
			  if(INFO_CLIP(4)) printf("dropping minerals\n");
			  ball.eleT += me->eleT;
			  ball.eleD += me->eleD;
			  ball.eleM += me->eleM;
			  //ball.money += me->cash;
			  me->eleT = 0;
			  me->eleD = 0;
			  me->eleM = 0;
			  //me->cash = 0;
			  SPlanet(&ball, orbiting);
			}

			if(me->eleS && (ball.eleS==0 || ball.factories==0)) {
			  ball.eleS += me->eleS;
			  me->eleS = 0;
			  ball.money += me->cash;
			  me->cash = 0;
			  SPlanet(&ball, orbiting);
			}
  } else if(orbiting) { //enemy planet
			if(is_armed(me)) me->enemy = rPlanet[orbiting-1];
			if(me->col) {
			  me->unCol=me->col;       //drop all on enemy
			  me->unplanet=orbiting;
			}
  }


	       switch(race) {   //here check for build/repair in space
		 case RACE_BOR:
		    if(orbiting) {
		      if(rPlanet[orbiting-1]==race||rPlanet[orbiting-1]==0) { //around friendly world
			LPlanet(&ball,orbiting);
			//first dump everything
			//ball.eleC += me->col;
			ball.eleT += me->eleT;
			ball.eleD += me->eleD;
			ball.eleM += me->eleM;
			//ball.money += me->cash;
			//ball.eleS += me->eleS;
			//me->col=0;
			me->eleT=0; me->eleD=0; me->eleM=0;
			//me->cash=0; me->eleS=0;

			if(me->damage) {
			  if(ball.eleS>10 && CargoR(me)>=10 && INFO_CLIP(3))
				printf("Using planetary supplies for repair.\n");
			  while( ball.eleS > 10 && CargoR(me)>=10 ) {
			    me->eleS += 10;
			    ball.eleS -= 10;
			    me->mission = SPECIAL;  //repair in space
			    me->warp = 0;
			  }
			}
			//if(INFO_CLIP(4)) printf("repair job\n");
			SPlanet(&ball,orbiting);
		      }
		    }
		    break;
		 case RACE_CRY:
		    if(CHEAT_CLIP(1)) {
			if(me->tbanks && CargoR(me) > 10) {
			  if(INFO_CLIP(4)) printf("building torps in space\n");
			  me->torp += random(3); //just add 0,1,2 torp
			}
		    }
		    break;
		 case 10: //rebels carriers build fighters in space...
		    //this is not cheating, perfectly fair since ship will
		    //automatically make fighters later, dont need to cheaply
		    //increase fighter count like with cylons and colonies
		    if(me->bays && orbiting
		       &&(rPlanet[orbiting-1]==race || rPlanet[orbiting-1]==0)
		       && rBase[orbiting-1]!=race ) {
			//make sure its not base so we dont jip it?
			//how about enemy base was there?

			LPlanet( &ball, orbiting );
			while(CargoR(me)>=10 && ball.eleS>=15 && ball.eleT>=3
			  && ball.eleM>=2) {
			  ball.eleS -= 5;
			  ball.eleT -= 3;
			  ball.eleM -= 2;
			  me->eleS += 5;
			  me->eleT += 3;
			  me->eleM += 2;
			}

			SPlanet( &ball, orbiting );
		    }
		    break;
		 case 9:  //cylons
		 case 11: //colonies
		    //these ships normally have to stop to do this, so this
		    //is cheating.  also this bypasses host fighter production
		    //whereas rebel code above does not.  I decided this was
		    //cheat mode 2, so minor that it could be mode 2 or 3.
		    if(CHEAT_CLIP(1)) {
			if(me->bays && CargoR(me) > 10) {
			  if(INFO_CLIP(4)) printf("building fighters in space\n");
			  me->torp += random(3);  //just add 0,1,2 fighters
			  //worry about having materials later and then
			  //remove the cheat clip (its fair then)
			}
		    }
		    if(CHEAT_CLIP(3)) {  //here at least get materials fairly
		      if(me->bays&&orbiting&&rPlanet[orbiting-1]==race
			  &&rBase[orbiting-1]!=race) {
			LPlanet( &ball, orbiting );
			while(CargoR(me)>=10 && ball.eleS>=15 && ball.eleT>=3
			  && ball.eleM>=2) {
			  ball.eleS -= 5;
			  ball.eleT -= 3;
			  ball.eleM -= 2;
			  me->torp += 1;
			}
			SPlanet( &ball, orbiting );
		      }
		    }
		    break;
		 default:
		    break;
	       }
}



//race specific special ships
void Specials() {
int I ;//AS LONG
SHIPTYPE me;
//HULLSPEC hull;
int min_tubes; //for non sentinel  (i.e. ship of the line)
int min_bays;  //for non sentinel
int max_damage; //until returns for repairs
//int orbiting;
//PLANTYPE ball;
int orbiting;
BASETYPE baseT;
//HULLSPEC hullv;
SHIPTYPE you;
int J;

   printf( "Setting Special Missions Way Points\n");
      for( I = 1 ; I<=500;I++){// 500
	 if( mapr[I-1] == race ) {
	    //shipSlot = I;
	    LShip(&me, I);
	    if(classlist[me.hull-1] == 9) {

	       some_ship_common_sense(&me);

	       assert(intercept_called==0);

	       switch(race) { //here define sentinels etc
	       case 1: //feds
			min_bays = 6;
			min_tubes = 6;
			max_damage = 19;
			break;
	       case 2: //lizards
			min_bays = 3;
			min_tubes = 2;
			max_damage = 59; //remember can take a beating
			//damage has less effect
			break;
	       case 9: //cylons
			min_bays = 7; //cybernauts sentinels
			min_tubes = 2;//cats paw is special
			max_damage = 19;
			break;
	       case 7: //tholians
			min_bays = 1;
			min_tubes = 1;    //no sentinel torpedo ships
			max_damage = 19;
			break;
	       case 11:                   //colonials
			min_bays = 8;
			min_tubes = 3;
			max_damage = 19;
			break;
	       default:
			min_bays = 3;
			min_tubes = 2;
			max_damage = 19;
			break;
	       }
	       if(am_i_fighter_pod(&me)) { //empire fighter pod
		 //fighter pods orbit homeworlds or maybe transfer
		 //fighters between bases

		 orbiting = get_orbit_planet(&me);
		 if(rBase[orbiting-1]==race && rPlanet[orbiting-1]==race) {
		   LBase( &baseT, orbiting );
		   if(baseT.storeF>=55) {
		     //base is getting full unload to fighter pod
		     while(CargoR(&me)&&baseT.storeF>30) {
		       baseT.storeF--;  //transfer fighter
		       me.torp++;
		     }
		   }
		   if(baseT.storeF<20) {
		     while(me.torp&&baseT.storeF<25) {
		       baseT.storeF++;  //transfer fighter
		       me.torp--;
		     }
		   }

		   //are there other friendly ships in orbit?
		   //or at least at same coordinates that is
		   for(J=1;J<=500;J++) {
		     if(mapr[J-1]==race && mapx[J-1]==me.xShip && mapy[J-1]==me.yShip) {
		       //give them fighters
		       LShip( &you, J );
		       if(you.bays==0) continue;
		       if(am_i_fighter_pod(&you)) continue;

		       if(INFO_CLIP(3)) printf("loading ship from pod\n");
		       while(me.torp && am_i_loaded_with_torps(&you)==0) {
			 me.torp--;
			 you.torp++;
		       }
		       SShip( &you, J );
		     }
		   }
		   //if so load them up with fighters from pod

		   SBase( &baseT, orbiting );

		 } else {
		   GOHOME(&me,0); //if not at home go home!
		 }

	       } else if(am_i_lizard_cruiser(&me)) {
		 if(me.damage<max_damage) {
		   if(me.col<10) {  //pick up
		     GOWAR(&me,124);
		   } else {      //drop off
		     GOWAR(&me,104);
		   }
		 } else {
		   GOHOME(&me,0); //notice _not_ refill mode need full load
		   //of men...  maybe later add few torps
		 }
	       } else if(am_i_a_spider_weaver(&me)) {
		   if(me.damage<max_damage) {
		       if( am_i_ok_on_torps(&me) ) {
			 GOWAR(&me,74);   //mode 74 is crystal web weaver
		       } else {
			 GOHOME(&me,1);
		       }
		   } else {
		     GOHOME(&me,1);
		   }
	       } else if(am_i_robot_cats_paw(&me)) {
		   if(me.damage<max_damage) {
		       if( am_i_ok_on_torps(&me) ) {
			 GOWAR(&me,75);   //mode 75 is robot mine layer
		       } else {
			 GOHOME(&me,1);
		       }
		   } else {
		     GOHOME(&me,1);
		   }
	       } else {  //default mode here
		 switch(race) { //how to behave with ships
		 default: //this is good enough for everyone else right now
		   if(me.damage<max_damage) {
		     if(me.bays>=min_bays||me.tbanks>=min_tubes) {
		       if( am_i_ok_on_torps(&me) ) {
			 GOWAR(&me,4);
		       } else {
			 GOHOME(&me,1);
		       }
		     } else { //not ship of the line use as guardian on some planet
		       if((me.tbanks||me.bays) && me.torp<10) {
			 GOHOME(&me,1);
		       } else {
			 GOWAR(&me,99);
		       }
		     }
		   } else {
		     GOHOME(&me,1);
		   }
		   break;
		 } //switch
	       } //else
	       SShip(&me,I);
	    } //If
	 } //If
      } //NEXT I
}



//destroyers and battleships here
void WarShips() {
int I ;//AS LONG
SHIPTYPE me;
//HULLSPEC hull;
int min_tubes; //for non sentinel  (i.e. ship of the line)
int min_bays;  //for non sentinel
int max_damage; //until returns for repairs
//int orbiting;
//PLANTYPE ball;

   printf( "Setting WAR Way Points\n");
      for( I = 1 ; I<=500;I++){// 500
	 if( mapr[I-1] == race ) {
	    //shipSlot = I;
	    LShip(&me, I);
	    if( classlist[me.hull-1] == 3 || classlist[me.hull-1] == 4) {

	       some_ship_common_sense(&me);

	       assert(intercept_called==0);

	       switch(race) { //here define sentinels etc
	       case 1: //feds
			min_bays = 6;
			min_tubes = 6;
			max_damage = 19;
			break;
	       case 2: //lizards
			min_bays = 3;
			min_tubes = 2;
			max_damage = 59; //remember can take a beating
			//damage has less effect
			break;
	       case 9: //cylons
			min_bays = 7; //cybernauts sentinels
			min_tubes = 2;//cats paw special so irrelevant
			max_damage = 19;
			break;
	       case 7: //tholians
			min_bays = 1;
			min_tubes = 1;    //no sentinel torpedo ships
			max_damage = 19;
			break;
	       case 11:                   //colonials
			min_bays = 8;
			min_tubes = 3;
			max_damage = 19;
			break;
	       default:
			min_bays = 3;
			min_tubes = 2;
			max_damage = 19;
			break;
	       }
	       switch(race) { //how to behave with ships
		 default: //this is good enough for everyone right now
		   if(me.damage<max_damage) {
		     if(me.bays>=min_bays||me.tbanks>=min_tubes) {
		       if( am_i_ok_on_torps(&me) ) {
			 GOWAR(&me,4);
		       } else {
			 GOHOME(&me,1);
		       }
		     } else { //not ship of the line use as guardian on some planet
		       if((me.tbanks||me.bays) && me.torp<10) {
			 GOHOME(&me,1);
		       } else {
			 GOWAR(&me,99);
		       }
		     }
		   } else {
		     GOHOME(&me,1);
		   }
		   break;
	       } //switch
	       SShip(&me,I);
	    } //If
	 } //If
      } //NEXT I
} //EnD sUb

int are_you_worthy_of_me(SHIPTYPE *local_me, SHIPTYPE *local_you)
{
  assert(local_me);
  assert(local_you);

  //also used for refueling, dont bother using battleship to refuel small
  //freighters etc, also dont use super transports to refuel small ships
  //wastes too much fuel
  switch(classlist[local_you->hull-1]) {
    case 1:
    case 2:
    case 7:
    case 9:
	if(classlist[local_me->hull-1]==8) return(0); //note no break here
	//since i want it to continue and also check for battleships
    case 3:
    case 8:
	if(classlist[local_me->hull-1]==4) return(0);
	break;
    //case 3:
    case 4:
    case 5:
    case 6:
	break;
    default:
	assert(0);
	break;
  }
  return(1);
}


int am_i_a_match_for_you(SHIPTYPE *local_me, SHIPTYPE *local_you)
{
  assert(local_me);
  assert(local_you);
  if(is_armed(local_me)==0) return(0);

  switch(classlist[local_me->hull-1]) {
    case 2:
    case 5:    //dont want these ships involved in chases
    case 6:
    case 7:
    case 8:
    case 9:
		return(0); //dont want specials intercepting ships unless web weavers
      //which is handled in a separate routine called retrieve
    case 1:
    case 3:
    case 4:
      if(is_armed(local_you))
      if(classlist[local_you->hull-1]==3||classlist[local_you->hull-1]==4
	||classlist[local_you->hull-1]==1) { //scouts, destroyers, bships
	  //check conditions and armaments to determine if sane to attack
	if(ABS(local_you->damage-local_me->damage)<15) {
	  //both ships in about the same condition

	  if((5*local_me->tbanks+3*local_me->bays)>=local_me->wbanks) { //primarily torpedo ship or carrier
	    if((3*local_me->tbanks+3*local_me->bays) <
	      (local_you->tbanks+local_you->bays)) { //this is suicide
	      return(0);  //you have more than three times the bays and banks
	      //notice how torpedo ships and carriers always attack beam
	      //weapon only ships because I have longer range!
	    }
	  } else {  //primarily beam weapon ship
	    if(2*local_me->wbanks < local_you->bays && local_you->torp>2*local_me->wbanks) {
	      return(0); //you have lots of bays im scared i can only kill
	      //twice my wbanks in fighters so check on your fullness
	    }
	    if(local_you->tbanks>=3 && local_you->torp>3) {
	      return(0); //you have many tbanks i will die if i attack
	    }
	  }

	} else if(local_me->damage>local_you->damage) {
	  //im more shot up than you!!! im hurt at least, not worth it.
	  return(0);
	} else { //youre more shot up than me heh heh heh
	  if(INFO_CLIP(4)) printf("target is a cripple (heh heh)\n");
	}
      } //if they are not armed attack anyway
      break;
    default:
      assert(0);  //unknown ship class
      break;
  }

  switch(classlist[local_you->hull-1]) {
    case 1:
    case 2:
    case 7:
    case 8:
    case 9:
	if(is_armed(local_me)) return(1);
	break;
    case 3:
    case 4:
    case 5:
    case 6:
	if(classlist[local_me->hull-1]==3||classlist[local_me->hull-1]==4)
		return(1);
	break;
    default:
	assert(0);
	break;
  }
  if(local_you->eleN==0 && is_armed(local_me)) return(1); //capture it
  return(0);
}

#define MAX_INTERCEPT   75
void Intercept() { //Refuel     translated completely
int I ;//AS LONG
long dx ;//AS LONG
long dy ;//AS LONG
long d ;//AS LONG
long fgD ;//AS LONG
int fghelp[MAX_INTERCEPT] ;//AS INTEGER  //these appear to be stuck ships -Miikka
int c,fgtank;
SHIPTYPE local_me;
SHIPTYPE local_you;
HULLSPEC hullv;
int oldxWay,oldyWay;
int nl=0;

	intercept_called++;

	for( I = 1; I<=MAX_INTERCEPT;I++){ // 6
		fghelp[I-1] = 0;
	} //NEXT I

	c = 1;
	printf( "Setting Intercept Way Points\n");
// scan for stuck ships to help out (computer is a fool for web mines)
		for( I = 1 ; I<=500;I++){// 500
	 if( mapr[I-1] && mapr[I-1] != race ) {
		 LShip(&local_me, I);
		 //this is rec check of ship in dominion
		 if(local_me.xShip>greatest_x||local_me.yShip>greatest_y) continue;
		 if(local_me.xShip<least_x||local_me.yShip<least_y) continue;

		 if(local_me.mission == CLOAK && local_me.eleN) continue; //dont see cloaked ships
		 if(get_orbit_planet(&local_me)>0) continue; //only in open space
		 if(local_me.eleN==0) continue; //not if out of fuel use retreive

		 if(in_a_minefield[I-1]) { //dont intercept if in enemy minefield
			if(random(100)<98) continue;  //still 2% chance
		 }

		 if( c <= MAX_INTERCEPT ) { //should check if can make land
			 fghelp[c-1] = I;
			 c = c + 1;
		 } //If
		 nl++;
	 } //If
		} //NEXT I
#ifdef DEBUG
	if(INFO_CLIP(2)&&c>1) printf("Found %d ships that need to be destroyed\n",c-1);
#endif

	for( c = 1 ; c<=MAX_INTERCEPT; c++){// 6
		if( fghelp[c-1] == 0) continue;
		if( fghelp[c-1] > 0 ) {     //redundant
	 fgD = 30000L;
	 fgtank = 0;        // this is ID of ship that is tanker???

	 LShip(&local_you, fghelp[c-1]); //target ship

		 for( I = 1 ; I<=500;I++){//   look for assistance
			 if( mapr[I-1] == race ) {
		  //shipSlot = I;
		  LShip(&local_me, I);
		  LHull(&hullv, local_me.hull);
		  if(local_me.mission == INTERCEPT || local_me.iTarget>0) continue; //im busy
		  if(local_me.mission == TOW || local_me.tow>0) continue;
		  //if(waypoint_eta(&local_me)>1) continue;
		  if(local_me.warp < local_you.warp) continue;
		  if(local_me.damage > 19) continue;
		  if(local_me.bays+local_me.tbanks && am_i_ok_on_torps(&local_me)==0) continue;

		  dx = mapx[I-1] - mapx[fghelp[c-1]-1];
		  dy = mapy[I-1] - mapy[fghelp[c-1]-1];
		  d = ABS(dx) + ABS(dy);
		  if(d>120&&race!=RACE_PRI) continue;
		  if(d>160&&race==RACE_PRI) continue; //privateers long range
		  if(d>fgD) continue;

		  if(is_armed(&local_me)==0) continue;
		  if(local_me.eleN < hullv.eleN/3) continue;
		  if(are_you_worthy_of_me(&local_me, &local_you)==0) continue;
		  if(am_i_a_match_for_you(&local_me, &local_you)==0) continue;

		  fgD = d;
		  fgtank = I;

			 } //If
		 } //NEXT I

	if( fgtank > 0 && fgtank <=500 ) {
		 //shipSlot = fgtank;
		 LShip(&local_me,fgtank);

		 dx = mapx[fghelp[c-1]-1] - local_me.xShip;
		 dy = mapy[fghelp[c-1]-1] - local_me.yShip;
		 //while ( ABS(dx) > 160 || ABS(dy) > 160){
		 //  dx = dx * .8 ;
		 //  dy = dy * .8;
		 //}
		 oldxWay = local_me.xWay; oldyWay = local_me.yWay;

		 local_me.xWay = dx;
		 local_me.yWay = dy;
		 local_me.warp = local_me.eng;

		 local_me.iTarget = fghelp[c-1];
		 local_me.mission = INTERCEPT;
		 local_me.enemy = mapr[fghelp[c-1]-1];

		 //LoadFuel(&local_me, fgtank);// standard cheating if at distance
#ifdef DEBUG
		 if(INFO_CLIP(4)) {
		LHull(&hullv,local_me.hull);
		printf("\nAvailable interceptor %s ID=%d eta %d class %d\n",
			hullv.nm, fgtank, waypoint_eta(&local_me),
			classlist[local_me.hull-1]);
		 }
#endif
		 if(can_i_make_it(&local_me)==0) {
		if(INFO_CLIP(4)) printf("I cant make it!\n");
		LoadFuel(&local_me,fgtank);
		local_me.xWay = oldxWay;
		local_me.yWay = oldyWay;
		local_me.mission = KILL;
		local_me.iTarget = 0;
		 }
		 SShip(&local_me, fgtank);
		 if(INFO_CLIP(2)) {
		printf("x");
		 } else {
			if(INFO_CLIP(1)) printf(".");
		 }
	 } else {
		if(INFO_CLIP(1)) printf(".");
	 }
		} //if

	} //NEXT c
	if(INFO_CLIP(1)&&nl) printf("\n");

} //EnD sUb



//call this after intercept
//and after warships but before retreive
//now also handles bringing back shot up buddies
#define MAX_CAPTURE   25
void Capture() { //Refuel     translated completely
int I ;//AS LONG
long dx ;//AS LONG
long dy ;//AS LONG
long d ;//AS LONG
long fgD ;//AS LONG
int fghelp[MAX_CAPTURE] ;//AS INTEGER  //these appear to be stuck ships -Miikka
int c,fgtank;
SHIPTYPE local_me;
SHIPTYPE local_you;
HULLSPEC hullv;
int oldxWay,oldyWay;

	intercept_called++;
	for( I = 1; I<=MAX_CAPTURE;I++){ // 6
		fghelp[I-1] = 0;
	} //NEXT I
	c = 1;
	if(race==RACE_CRY) printf("Setting Web Capture Way Points\n");
	else printf( "Setting Capture Way Points\n");
// scan for stuck ships to capture
		for( I = 1 ; I<=500;I++){// 500
	 if( mapr[I-1] && mapr[I-1] != race ) {
		 LShip(&local_me, I);
		 //this is rec check of ship in dominion
		 if(local_me.xShip>greatest_x||local_me.yShip>greatest_y) continue;
		 if(local_me.xShip<least_x||local_me.yShip<least_y) continue;

		 if(local_me.eleN!=0) continue; //not out of fuel yet

		 if(in_a_minefield[I-1]) { //dont intercept if in enemy minefield
			if(random(100)<98) continue;  //still 2% chance
		 }
		 if( c <= MAX_CAPTURE ) { //should check if can make land
			 fghelp[c-1] = I;
			 c = c + 1;
		 }
	 }
	 if( mapr[I-1] && mapr[I-1] == race ) {
		 LShip(&local_me, I);
		 //this is rec check of ship in dominion
		 if(local_me.xShip>greatest_x||local_me.yShip>greatest_y) continue;
		 if(local_me.xShip<least_x||local_me.yShip<least_y) continue;

		 if(local_me.damage<60) continue; //not smashed yet
		 if(race==RACE_LIZ&&local_me.damage<100) continue;

		 if(in_a_minefield[I-1]) { //dont intercept if in enemy minefield
			if(random(100)<98) continue;  //still 2% chance
		 }

		 if( c <= MAX_CAPTURE ) { //should check if can make land
			 fghelp[c-1] = I;
			 c = c + 1;
		 }
	 }

		} //NEXT I



#ifdef DEBUG
	if(INFO_CLIP(2)&&c>1) printf("Found %d ships that need to be captured/towed\n",c-1);
#endif

	for( c = 1 ; c<=MAX_CAPTURE; c++){// 6
//                if (fghelp[c-1] == 0) continue;
		if( fghelp[c-1] > 0 ) {     //redundant
	 fgD = 30000L;
	 fgtank = 0;        // this is ID of ship that is tanker???
	 LShip(&local_you, fghelp[c-1]); //target ship
		 for( I = 1 ; I<=500;I++){//   look for assistance
			 if( mapr[I-1] == race ) {
		  //shipSlot = I;
		  LShip(&local_me, I);
		  LHull(&hullv, local_me.hull);

		  if(local_me.mission == INTERCEPT || local_me.iTarget>0) continue; //im busy
		  if(local_me.mission == TOW || local_me.tow>0) continue;

		  if(classlist[local_me.hull-1]!=EXPLORER
			&&classlist[local_me.hull-1]!=EGG
			&&classlist[local_me.hull-1]!=7 //fuel tanker
			&&classlist[local_me.hull-1]!=DESTROYER) continue;
		  if(local_me.eng<5) continue;
		  if(local_me.damage>9) continue;
		  if(local_me.eleN < hullv.eleN/3) continue;

		  if(fig.onetow==0 && hullv.engines<2) continue;

		  dx = mapx[I-1] - mapx[fghelp[c-1]-1];
		  dy = mapy[I-1] - mapy[fghelp[c-1]-1];
		  d = ABS(dx) + ABS(dy);

		  if(d>ABS(local_me.xWay)+ABS(local_me.yWay)) continue;
		  //if its closer than current waypoint that is
		  //automatically compensates for many stuck ships

		  if( d<150 && d < fgD ) {  //not more than 150 ly away
			fgD = d;
			fgtank = I;
		  } //If
			 } //If
		 } //NEXT I

	if( fgtank > 0 && fgtank <=500 ) {
		 //shipSlot = fgtank;
		 LShip(&local_me,fgtank);

		 dx = mapx[fghelp[c-1]-1] - local_me.xShip;
		 dy = mapy[fghelp[c-1]-1] - local_me.yShip;

		 oldxWay = local_me.xWay; oldyWay = local_me.yWay;

		 local_me.xWay = dx;
		 local_me.yWay = dy;
		 local_me.warp = local_me.eng;

		 if(dx==0&&dy==0) { //here is tow portion
			local_me.iTarget = 0;
			local_me.mission = TOW;
			local_me.enemy = 0; //dont want accidental kill
			local_me.tow = fghelp[c-1];
			//find nearest starbase to tow to
			//done in retreive
		 }
#ifdef DEBUG
		 if(INFO_CLIP(4)) {
		LHull(&hullv,local_me.hull);
		printf("Available Retriever %s ID=%d eta %d class %d\n",
			hullv.nm, fgtank, waypoint_eta(&local_me),
			classlist[local_me.hull-1]);
		 }
#endif
		 LoadFuel(&local_me,fgtank);
		 if(can_i_make_it(&local_me)==0) {
		if(INFO_CLIP(4)) printf("I cant make it!\n");
		LoadFuel(&local_me,fgtank);
		local_me.xWay = oldxWay;
		local_me.yWay = oldyWay;
		local_me.mission = KILL;
		local_me.iTarget = 0;
		local_me.tow = 0;
		 }
		 SShip(&local_me, fgtank);
		 if(INFO_CLIP(2)) {
		printf("x");
		 } else {
			if(INFO_CLIP(1)) printf(".");
		 }
	 } else {
		if(INFO_CLIP(1)) printf(".");
	 }
		} //if
	} //NEXT c
	if(INFO_CLIP(1)&&fghelp[0]) printf("\n");
} //EnD sUb



//call this after capture and after warships
void Retreive() { //bring back captured (no fuel) ships to starbases
int I ;//AS LONG
int nl=0;
SHIPTYPE me;

	if(race==RACE_CRY) printf("Setting Web Retrieval Way Points\n");
	else printf( "Setting Tow Way Points\n");

	for( I = 1 ; I<=500; I++){
	  if(mapr[I-1]!=race) continue;
	  LShip( &me, I );
	  if(me.mission != TOW) continue;
	  printf(".");
	  assert(me.tow);
	  GOHOME( &me, 0 ); //find nearest base and go there
	  //enemy ships will be captured automatically friendlies will be fixed
	  SShip( &me, I );
	  nl++;
	}
	if(nl) printf("\n");
}



void Alchemy () {  //standard computer cheating here finally undone Miikka
		   //now its fair
int I ;//AS LONG
int orbiting ;//AS LONG
//long x1 ;//AS LONG
//long size ;//AS LONG
//int fgN=0,fgM=0;
SHIPTYPE me;
PLANTYPE plan;
int plan_highest_metal, plan_lowest_metal;
//long minimum_metal;
//long minimum_fuel

//   'hull = 104 netronic refinery
//   'hull = 105 merlin class
   printf( "Checking for Alchemy ships\n");

   //count through me, find orbiting
    for( I = 1 ; I<=500; I++){// 500
	 if( mapr[I-1] == race ) {
	    //assert(me.ID==I);
	    LShip( &me, I );
	    if(me.hull==105 || me.hull==104) {
	      some_ship_common_sense(&me);
	      if(CHEAT_CLIP(1)) {
		if(me.tbanks && me.torp<10 && CargoR(&me)) me.torp++;
		if(me.bays && me.torp<10 && CargoR(&me)) me.torp++;
	      }
	    //special abilities used here except web mines
	      orbiting=get_orbit_planet(&me);
	      if(orbiting!=0 && rPlanet[orbiting-1]==race) { //orbiting
		//must be clipped first or will crash
		//here orbiting friendly world
		if(me.eleN==0) LoadFuel( &me, me.ID );

		LPlanet(&plan,orbiting);
		if(me.hull==104) { //use greatest metal to make fuel
		  //first dump everything back to planet
		  plan.eleD += me.eleD;
		  plan.eleT += me.eleT;
		  plan.eleM += me.eleM;
		  plan.eleS += me.eleS;
		  plan.money += me.cash;

		  me.eleD = 0; me.eleM = 0; me.eleT = 0; me.eleS = 0;
		  me.cash = 0;

		  if(me.eleN > 5 ) { //dont stockpile more than 450
			if(INFO_CLIP(3)) {
			  printf("Dumping N: %d from refinery.\n",
			  me.eleN-5);
			}

			//assumes made in refinery (not true always)
			//cheap hack but best there is for now
			total_eleN_production += (me.eleN - 5);

			plan.eleN += me.eleN;
			plan.eleN -= 5;
			me.eleN = 5;
		  }
		  plan_highest_metal=3;
		  //our planet is about to explode!!! Fuel is leaking everywhere!
		  while(plan.eleN<15000&&plan_highest_metal&&plan.eleS>500&&FuelR(&me)>30&&CargoR(&me)>60) {
		    plan_highest_metal=get_plan_highest_metal(&plan);
		    switch(plan_highest_metal) {
		      case 1:
			if(plan.eleM<4000) {
			  plan_highest_metal=0;
			} else {
			  plan.eleM -= 30;
			  me.eleM += 30;

			  total_eleM_consumption += 30;
			}
			break;
		      case 2:
			if(plan.eleD<4000) {
			  plan_highest_metal=0;
			} else {
			  plan.eleD -= 30;
			  me.eleD += 30;

			  total_eleD_consumption += 30;
			}
			break;
		      case 3:
			if(plan.eleT<4000) {
			  plan_highest_metal=0;
			} else {
			  plan.eleT -= 30;
			  me.eleT += 30;

			  total_eleT_consumption += 30;
			}
			break;
		      default:
			exit(1);
			break;
		    }//switch
		    if(plan_highest_metal) {
		      me.eleS += 30;
		      plan.eleS -= 30;

		      total_eleS_consumption += 30;
		    }

		  }//while
		  plan_highest_metal=3;
		  //here we are just swimming in fuel up to our armpits
		  while(plan.eleN<5000&&plan_highest_metal&&plan.eleS>250&&FuelR(&me)>30&&CargoR(&me)>60) {
		    plan_highest_metal=get_plan_highest_metal(&plan);
		    switch(plan_highest_metal) {
		      case 1:
			if(plan.eleM<2000) {
			  plan_highest_metal=0;
			} else {
			  plan.eleM -= 30;
			  me.eleM += 30;
			  total_eleM_consumption += 30;
			}
			break;
		      case 2:
			if(plan.eleD<2000) {
			  plan_highest_metal=0;
			} else {
			  plan.eleD -= 30;
			  me.eleD += 30;
			  total_eleD_consumption += 30;
			}
			break;
		      case 3:
			if(plan.eleT<2000) {
			  plan_highest_metal=0;
			} else {
			  plan.eleT -= 30;
			  me.eleT += 30;
			  total_eleT_consumption += 30;
			}
			break;
		      default:
			exit(1);
			break;
		    }//switch
		    if(plan_highest_metal) {
		      me.eleS += 30;
		      plan.eleS -= 30;
		      total_eleS_consumption += 30;
		    }

		  }//while
		  plan_highest_metal=3;
		  //here we have a reasonable but not large amount
		  while(plan.eleN<900&&plan_highest_metal&&plan.eleS>120&&FuelR(&me)>30&&CargoR(&me)>60) {
		    plan_highest_metal=get_plan_highest_metal(&plan);
		    switch(plan_highest_metal) {
		      case 1:
			if(plan.eleM<700) {
			  plan_highest_metal=0;
			} else {
			  plan.eleM -= 30;
			  me.eleM += 30;
			  total_eleM_consumption += 30;
			}
			break;
		      case 2:
			if(plan.eleD<700) {
			  plan_highest_metal=0;
			} else {
			  plan.eleD -= 30;
			  me.eleD += 30;
			  total_eleD_consumption += 30;
			}
			break;
		      case 3:
			if(plan.eleT<700) {
			  plan_highest_metal=0;
			} else {
			  plan.eleT -= 30;
			  me.eleT += 30;
			  total_eleT_consumption += 30;
			}
			break;
		      default:
			exit(1);
			break;
		    }//switch
		    if(plan_highest_metal) {
		      me.eleS += 30;
		      plan.eleS -= 30;
		      total_eleS_consumption += 30;
		    }

		  }//while
		  plan_highest_metal=3;
		  //below 100 fuel means severe fuel shortage
		  while(plan.eleN<200&&plan_highest_metal&&plan.eleS>60&&FuelR(&me)>30&&CargoR(&me)>60) {
		    plan_highest_metal=get_plan_highest_metal(&plan);
		    switch(plan_highest_metal) {
		      case 1:
			if(plan.eleM<300) {
			  plan_highest_metal=0;
			} else {
			  plan.eleM -= 30;
			  me.eleM += 30;
			  total_eleM_consumption += 30;
			}
			break;
		      case 2:
			if(plan.eleD<300) {
			  plan_highest_metal=0;
			} else {
			  plan.eleD -= 30;
			  me.eleD += 30;
			  total_eleD_consumption += 30;
			}
			break;
		      case 3:
			if(plan.eleT<300) {
			  plan_highest_metal=0;
			} else {
			  plan.eleT -= 30;
			  me.eleT += 30;
			  total_eleT_consumption += 30;
			}
			break;
		      default:
			exit(1);
			break;
		    }//switch
		    if(plan_highest_metal) {
		      me.eleS += 30;
		      plan.eleS -= 30;
		      total_eleS_consumption += 30;
		    }

		  }//while
		  plan_highest_metal=3;
		  //here we are in super critical fuel shortage
		  while(plan.eleN<100&&plan_highest_metal&&plan.eleS>3&&FuelR(&me)>3&&CargoR(&me)>6) {
		    plan_highest_metal=get_plan_highest_metal(&plan);
		    switch(plan_highest_metal) {
		      case 1:
			if(plan.eleM<3) {
			  plan_highest_metal=0;
			} else {
			  plan.eleM -= 3;
			  me.eleM += 3;
			  total_eleM_consumption += 3;
			}
			break;
		      case 2:
			if(plan.eleD<3) {
			  plan_highest_metal=0;
			} else {
			  plan.eleD -= 3;
			  me.eleD += 3;
			  total_eleD_consumption += 3;
			}
			break;
		      case 3:
			if(plan.eleT<3) {
			  plan_highest_metal=0;
			} else {
			  plan.eleT -= 3;
			  me.eleT += 3;
			  total_eleT_consumption += 3;
			}
			break;
		      default:
			exit(1);
			break;
		    }//switch
		    if(plan_highest_metal) {
		      me.eleS += 3;
		      plan.eleS -= 3;
		      total_eleS_consumption += 3;
		    }

		  }//while
		}//refinery

		if(me.hull==105) { //make metal that is lowest
		  //dump all metal onboard to planet surface?
		  plan.eleD += me.eleD;
		  plan.eleT += me.eleT;
		  plan.eleM += me.eleM;
		  plan.eleS += me.eleS;
		  plan.money += me.cash;

		  //assumes it was made in merlin (not always true)
		  //cheap hack but best there is for now
		  total_eleM_production += me.eleM;
		  total_eleD_production += me.eleD;
		  total_eleT_production += me.eleT;

		  if(me.eleD+me.eleT+me.eleM)
		  if(INFO_CLIP(3)) {
			  printf("Dumping T: %d D: %d M: %d from merlin.\n",
			  me.eleT,me.eleD,me.eleM);
		  }
		  me.eleD = 0; me.eleM = 0; me.eleT = 0; me.eleS = 0;
		  me.cash = 0;
		  if(me.eleN > 5 ) { //dont stockpile more than 5
			if(INFO_CLIP(5)) {
			  printf("Dumping N: %d from merlin.\n",
			  me.eleN-5);
			}
			plan.eleN += me.eleN;
			plan.eleN -= 5;
			me.eleN = 5;
		  }

		  //if alot of metal then dont make more
		  //rather build up supplies for some emergency etc

		  //critical metal shortage
		  if(plan.eleD<200 || plan.eleM<200 || plan.eleT<200) {
		    while(plan.eleS>9&&CargoR(&me)>9) {
		      me.eleS += 9;
		      plan.eleS -= 9;
		      total_eleS_consumption += 9;
		    }
		  }
		  //generic metal amount
		  if(plan.eleD<700 || plan.eleM<700 || plan.eleT<700) {
		    while(plan.eleS>150&&CargoR(&me)>30) {
		      me.eleS += 30;
		      plan.eleS -= 30;
		      total_eleS_consumption += 30;
		    }
		  }
		  //very high metal amount
		  if(plan.eleD<2000 || plan.eleM<2000 || plan.eleT<2000) {
		    while(plan.eleS>plan.eleM/2&&CargoR(&me)>30) {
		      me.eleS += 30;
		      plan.eleS -= 30;
		      total_eleS_consumption += 30;
		    }
		  }
		  //extremely high metal amount
		  if(plan.eleD>=2000 && plan.eleM>=2000 && plan.eleT>=2000) {
		    while(plan.eleS>plan.eleM&&CargoR(&me)>30) {
		      me.eleS += 30;
		      plan.eleS -= 30;
		      total_eleS_consumption += 30;
		    }
		  }
		  me.fCode[0] = 'a';
		  me.fCode[1] = 'l';
		  //me.fCode[2] = 'm';
		  plan_lowest_metal=get_plan_lowest_metal(&plan);
		  if(plan_lowest_metal==1) me.fCode[2] = 'm';
		  if(plan_lowest_metal==2) me.fCode[2] = 'd';
		  if(plan_lowest_metal==3) me.fCode[2] = 't';
		  if(random(6)==3) { //GEEK GEEK!!!! compensate for cheat
		    //oops i messed up friendly code!!!! im jipped!!!
		    me.fCode[0] = 's'; //accidentally hit s key instead of a
		  }
		}//merlin
		SPlanet( &plan, orbiting );
	      } else if(orbiting==0) { //not orbiting friendly planet oh oh
		if(INFO_CLIP(2)) printf("Alchemy ship %d has gone BERZERK!!!\n", me.ID);
		GOHOME(&me,0);
		//maybe i should go attack others too as super berzerk mode
	      }
	    }//i have fuel aboard can alchemize
	    SShip( &me, I );
	 }//mapr is race
    }//next I
#ifdef COMPUTER_CHEATS_TOO_MUCH
   for( I = 1 ; I<=500; I++){// 500
     if( mapr[I-1] == race ) {
	//assert(me.ID==I);
	LShip(&me, I);
	if( me.hull == 104 ) fgN++;   //refinery
	if( me.hull == 105 ) fgM++;   //merlin
     } //If
   }

   if(fgN==0 && fgM==0) return;
   if(CLIP_CHEAT(1)==0) return;  //only if in level 0 or 1 cheat mode
   //here a single merlin alchemizes all planets at once,
   //and a single refinery makes fuel for all planets.
   //Jip is computer does not use more than one merlin or refinery.
   //extras are nonfunctional.
   //ive decided this is only level 1 cheating though it could be level 0

   if( fgN || fgM ) {
	 for( p = 1 ; p<=500;p++){// 500
	    if( rPlanet[p-1] == race ) {
	       LPlanet(&plan, p);
	       if( plan.pNum == race ) {
		  if( fgN == 1 ) {
		     if( plan.eleN < 200 ) {
			if( plan.eleD > 200 || plan.eleT > 200 || plan.eleM > 200 ) {
			   if( plan.eleS > 200 ) {
			      plan.eleS = plan.eleS - 100;
			      plan.eleN = plan.eleN + 100;
			      if( plan.eleD > 200 ) {
				 plan.eleD = plan.eleD - 100 ;
			      } else if( plan.eleT > 200 ) {
				 plan.eleT = plan.eleT - 100 ;
			      } else if( plan.eleM > 200 ) {
				 plan.eleM = plan.eleM - 100 ;
			      } //If
			   } //If
			} //If
		     } //If
		  } //If
		  if( fgM == 1 ) {
		     if( plan.eleS > 200 ) {
			plan.eleS = plan.eleS - 90;
			plan.eleM = plan.eleM + 10;
			plan.eleD = plan.eleD + 10;
			plan.eleT = plan.eleT + 10;
		     } //If
		  } //If
	       } //If
	       DEBUG_MACRO;
	       SPlanet(&plan,p);
	    } //If
	 } //NEXT p
   } //If
#endif
} //EnD sUb




//alters planet.hst
void LoadFuel(SHIPTYPE *me_too, int myslot) { //should never use myslot
// here computer ships can beam fuel across great
//distances as long as no enemies are around to see it
//long x1 ;//AS LONG
//long size ;//AS LONG
int p ;//AS LONG
long max ;//AS LONG
long fgmax ;//AS LONG
long req;
int x,y,fg,I;
HULLSPEC hull;
SHIPTYPE you;
PLANTYPE plan;

   assert(me_too);
   assert(myslot<=500 && myslot>=1);
   assert(me_too->ID==myslot);

   //abort if im in an (enemy) web mine field
   if(in_a_minefield[myslot-1] && wmine[in_a_minefield[myslot-1]-1]) {
     if(INFO_CLIP(4)) printf("Distress: Im stuck in the web!\n");
     return;
   }
   //


   LHull(&hull, me_too->hull );
   req = hull.eleN - me_too->eleN;
   req *= 0.8;

   if(CLIP_CHEAT( 2 )) {

   x = me_too->xShip;
   y = me_too->yShip;
   fg = 0;

   //this section not used if im towing somebody
   if(me_too->mission != TOW)
   for( I = 1 ; I<=500; I++){// 500          // 80 ly from enemy ship?
      if( mapr[I-1] != race && mapr[I-1] > 0 ) {
	 if( ABS(x - mapx[I-1]) < 80 ) {
	    if( ABS(y - mapy[I-1]) < 80 ) {
	       LShip( &you, I );
	       if(you.eleN) fg = 1;  //ok if hes got no fuel
	    } //If
	 } //If
      } //If
   } //NEXT I


   for( I = 1 ; I<=500; I++){// 500         // 20 ly from enemy planet?
      if( rPlanet[I-1] != race && rPlanet[I-1] > 0 ) {
	 if( ABS(x - xPlanet[I-1]) < 20 ) {
	    if( ABS(y - yPlanet[I-1]) < 20 ) {
	       fg = 1;
	    } //If
	 } //If
      } //If
   } //NEXT I

   if( fg == 0 ) {            // if no enemies nearby you can cheat???
      max = 0;
	 for( p = 1 ; p<=500;p++){     //  find own planet with most fuel
	    if( rPlanet[p-1] == race ) {
	       LPlanet(&plan, p);
	       if( max < plan.eleN ) {
		   max = plan.eleN;     // max is fuel available
		   fgmax = p;
	       }
	    }
	 }
	 if( max-10 < req ) { req = MAX(0,(max-10)); }  // if not enough just get all
	 if( fgmax > 0 && fgmax<=500 ) {
	    if(INFO_CLIP(4)) printf("beaming fuel...\n");
	    LPlanet(&plan, fgmax);
	    plan.eleN -= req;
	    me_too->eleN += req;

	    //this is cheap hack but best there is for now
	    //should find exact fuel useage
	    total_eleN_consumption += req;

	    //DEBUG_MACRO;
	    SPlanet(&plan, fgmax); //was fgmax should be p
	 } //If
   } //If

   } //clip cheat

//oops note Tim forgot case where you are at homeworld but have enemy ships
//nearby!!!
//lets try this again below.  my freighters were at home with >5000 fuel
//on planet but there was an enemy ship nearby (out of fuel) so they
//couldn't refuel!!!
   req = hull.eleN - me_too->eleN;
   req *= 0.7;
   if( req ) {   //always true
      max = 0; fgmax=0;
      for( p = 1 ; p<=500&&max==0;p++){     //  find own planet with most fuel
	  if( (rPlanet[p-1] == race) && (xPlanet[p-1]==(me_too->xShip))
	  && (yPlanet[p-1]==(me_too->yShip)) ) {
	     LPlanet(&plan, p);       // this is what im orbiting
	     max = plan.eleN;     // max is fuel available
	     fgmax = p;
	     //break;  mental note: dont use break
	  }
      }   //breaks after orbit// p==501 if no planet found
      if(fgmax>0&&fgmax<=500) {
	if( max-10 < req ) { req = MAX(0,(max-10)); }  // if not enough just get all
	LPlanet(&plan, fgmax);
	plan.eleN -= req;
	me_too->eleN += req;
	total_eleN_consumption += req;
	//DEBUG_MACRO;
	SPlanet(&plan, fgmax); //
      } // else not in orbit
   } //If
} //EnD sUb


int ship_needs_renaming(SHIPTYPE *me)
{
  int cp;
  HULLSPEC hullv;
  int result;

  assert(me);
  LHull( &hullv, me->hull );

  for(result=0,cp=0;cp<=17;cp++) {  //compare first 17 letters in names
    if(tolower(hullv.nm[cp])!=tolower(me->nm[cp])) result++;
  }
  if(me->nm[0]=='S' && me->nm[1]=='H' && me->nm[2]=='I' && me->nm[3]=='P') {
    //ships is one of the originals, should I rename it or not?
    //keeping the name of original ship is sort of cool after all...

    me->nm[15]=0;  //clip name here since there are trailing bug chars
  }
  if(result) return(0);
  return(1);
}


void rename_ship(SHIPTYPE *me)
{
  int orbiting,cp;
  char mini_tmp[40];

  assert(me);

  orbiting = get_orbit_planet(me);

  //MODULE BEGIN     rename ships
	      //it a cool name and maybe purpose
	      for(cp=1;cp<=20;cp++) me->nm[cp-1]=0;
	      sprintf(me->nm,"%s\0",RNDNAME(me));

	      if(orbiting) {

	      sprintf(mini_tmp,"%s\0", PLANETNAME(orbiting));
	      mini_tmp[10]=0;
	      //for(cp=1;cp<=20;cp++) me->nm[cp-1]=0;

	      if(me->hull==105) {
		sprintf(me->nm,"%s Merlin\0", mini_tmp);
	      } else if(me->hull==104) {
		sprintf(me->nm,"%s Refinery\0", mini_tmp);
	      } else if(me->eng<=4) {
		sprintf(me->nm,"%s Sentinel\0", mini_tmp);
	      }


	      //SPECIAL MISSIONS SHIPS HERE
	      if(race==RACE_CRY) {
		if(me->hull==66) { //opal torpedo boat

		  switch(random(10)) {
		  case 0:
			sprintf(me->nm,"Wolf Spider\0");
			break;
		  case 1:
			sprintf(me->nm,"Lynx Spider\0");
			break;
		  case 2:
			sprintf(me->nm,"Tarantula\0");
			break;
		  case 3:
			sprintf(me->nm,"Black Widow\0");
			break;
		  case 4:
			sprintf(me->nm,"Brown Recluse\0");
			break;
		  case 5:
			sprintf(me->nm,"Crab Spider\0");
			break;
		  case 6:
			sprintf(me->nm,"Trapdoor Spider\0");
			break;
		  case 7:
			sprintf(me->nm,"Bird Spider\0");
			break;
		  case 8:
			sprintf(me->nm,"Orbweaver\0");
			break;
		  case 9:
			sprintf(me->nm,"Jumping Spider\0");
			break;
		  default:
			sprintf(me->nm,"%s Arachnid\0",mini_tmp);
			break;
		  }
		}
	      }


	      }//orbiting


	      //some race specific gizmos  IKV for Klingon
	      if(race==RACE_KLI) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='I'; me->nm[1]='K'; me->nm[2]='V'; //Imprl Kli Vessel
		}
	      }
	      if(race==RACE_EMP) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='I'; me->nm[1]='S'; me->nm[2]='D'; //Imprl Star Dest
		}
	      }
	      if(race==RACE_LIZ) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='S'; me->nm[1]='S'; me->nm[2]='S'; //Tyran Rex
		}
	      }
	      if(race==RACE_ROM) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='I'; me->nm[1]='R'; me->nm[2]='F'; //Tyran Rex
		}
	      }
	      if(race==RACE_CYL) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='1'+random(9);
		  me->nm[1]='1'+random(9);
		  me->nm[2]='1'+random(9); //Tyran Rex
		}
	      }
	      if(race==RACE_BOR) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='A';//+random(9);
		  me->nm[1]='S';//+random(9);
		  me->nm[2]='M';//+random(9); //Tyran Rex
		}
	      }
	      if(race==RACE_PRI) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='X';//+random(9);
		  me->nm[1]='X';//+random(9);
		  me->nm[2]='X';//+random(9); //Tyran Rex
		}
	      }
	      if(race==RACE_CRY) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='G';//+random(9);
		  me->nm[1]='e';//+random(9);
		  me->nm[2]='m';//+random(9); //Tyran Rex
		}
	      }
	      if(race==RACE_COL) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='C';//+random(9);
		  me->nm[1]='O';//+random(9);
		  me->nm[2]='L';//+random(9); //Tyran Rex
		}
	      }
	      if(race==RACE_REB) {
		if(me->nm[0]=='U' && me->nm[1]=='S' && me->nm[2]=='S') {
		  me->nm[0]='R';//+random(9);
		  me->nm[1]='E';//+random(9);
		  me->nm[2]='B';//+random(9); //Tyran Rex
		}
	      }
	      //rebels and colonies have no special names use USS??

	      if(CLIP_INFO(2)) printf("Renaming [ship %d] %s\n", me->ID, me->nm);
//MODULE END      rename ships


}


void init_fleet_missions(void)
{
      int I,original_mission;
      int orbiting;
      SHIPTYPE me;
      PLANTYPE plan;


      for( I = 1 ; I<=500; I++){// 500
	 if( mapr[I-1] == race ) {
	    //assert(me.ID==I);
	    LShip( &me, I );
	    original_mission=me.mission;
	    //'*** KILL MISSION 4 ***

	    // randomize friendly codes every once in a while
	    if(random(3)==1&&me.hull!=105) {
	      me.fCode[0] = random( 26 ) + 'a';
	      me.fCode[1] = random( 26 ) + 'a';
	      me.fCode[2] = random( 26 ) + 'a';
	    }
	    if(me.mission == INTERCEPT) {
	      if(me.iTarget==0||mapr[me.iTarget-1]==0) me.mission = EXPLORE;
	      if(is_armed(&me)==0) me.mission = EXPLORE;
	      if(me.eleN<20||can_i_make_it(&me)==0) me.mission = EXPLORE;
	      if(me.xWay==0 && me.yWay==0) {
		//im there but getting jipped somehow, maybe go into kill
		//mode or something to prevent more jip...
		if(is_armed(&me)) {  //maybe should tow back to home base?
		  me.mission = KILL; //for now just destroy it
		  me.enemy = mapr[me.iTarget-1];
		} else {
		  me.mission = EXPLORE;
		  me.enemy = 0;
		}
	      }
	      if(me.mission == INTERCEPT) {
		if(CLIP_INFO(3)) printf("Ship %i Intercepting ship %i eta %d\n",
			I,me.iTarget,waypoint_eta(&me));
		continue;
	      }
	      //no longer intercepting, dont know what to do!!!
	      if(CLIP_INFO(3)) printf("Ship %i CANCELLING Intercepting ship %i eta %d\n",
			I,me.iTarget,waypoint_eta(&me));
	      me.iTarget = 0;
	      me.xWay = 0; me.yWay = 0;
	    }
	    if(me.mission == TOW) {

	      if(me.tow==0||mapr[me.tow-1]==0) me.mission = EXPLORE;
	      //if(me.mission == TOW && mapr[me.tow-1]==race) me.mission = EXPLORE;
	      //should check if at friendly starbase stop tow there
	      if(am_i_at_friendly_base(me.ID)) me.mission = EXPLORE;

	      //if(is_armed(&me)==0) me.mission = EXPLORE;
	      LoadFuel( &me, me.ID );
	      if(can_i_make_it(&me)==0) me.mission = EXPLORE;

	      if(me.mission == TOW) {
		if(CLIP_INFO(3)) printf("Ship %i Towing ship %i eta %d\n",
			I,me.tow,waypoint_eta(&me));
		continue;
	      }
	      //no longer intercepting, dont know what to do!!!
	      if(CLIP_INFO(3)) printf("Ship %i CANCELLING towing ship %i eta %d\n",
			I,me.iTarget,waypoint_eta(&me));
	      me.iTarget = 0;
	      me.xWay = 0; me.yWay = 0;
	    }


	    //standard default behavior for some missions
	    if(me.mission==0||me.mission==EXPLORE||me.mission==KILL||
	       me.mission==SPECIAL||me.mission==SENSOR_SWEEP)
	    if(is_armed(&me)) {
	      me.mission = KILL;
	    } else {
	      me.mission = EXPLORE;
	    }
	    //mine layers
	    if(me.mission==LAY_MINES) {
	      if(random(200)!=0)  //99.5% chance lay web mines inst normal ones
		if(race==RACE_CRY&&fig.web) me.mission = SPECIAL; //web mines instead

	      if(INFO_CLIP(4)) printf("laying mines...\n");
	      if(me.torp>=80) {
		me.fCode[0] = 'm';
		me.fCode[1] = 'd';
		me.fCode[2] = 'q';
	      } else if(me.torp>=40) {
		me.fCode[0] = 'm';
		me.fCode[1] = 'd';
		me.fCode[2] = 'h';
	      } else {  //let em all go!
		me.fCode[0] = 'a'+random(26);
		me.fCode[1] = 'a'+random(26);
		me.fCode[2] = 'a'+random(26);
	      }
	    }

	    if(me.eleN>0) {
	    //special abilities used here except web mines
	      orbiting=get_orbit_planet(&me);
	      if(orbiting!=0 && rPlanet[orbiting-1]==race) { //orbiting
		//must be clipped first or will crash
		//here orbiting friendly world
		LPlanet(&plan,orbiting);
		switch(race) {
		case RACE_KLI:
			if((plan.eleC>=100000L)&&(me.xWay==0&&me.yWay==0)) {
			    if((random(5)+1)==1) {
				me.mission = SPECIAL;//pillage 20%
			    }
			}
			break;
		case RACE_LIZ:
			if(me.xWay==0&&me.yWay==0)
			  if(random(5)!=0) me.mission = SPECIAL;//hiss 80%
			break;
		case RACE_FED:
			if(rBase[orbiting-1]==race) {
			  if(me.xWay==0&&me.yWay==0) {
			    if(is_ship_obsolete(&me) && random(100)<90) {
				me.mission = SPECIAL;//super refit 90%
			    }
			    if(random(100)<10) {
				me.mission = SPECIAL;//super refit 10%
			    }
			  }
			}
			break;
		default:
			break;
		}

	      } else if(orbiting!=0 && rPlanet[orbiting-1]!=race
			&& rPlanet[orbiting-1]!=0) {
	      //orbiting enemy world
		switch(race) {
		case RACE_ROM:               //super spy mission
		case RACE_REB:
			if(me.xWay==0&&me.yWay==0)
			    me.mission = SPECIAL;//rebel ground attack
			break;
		default:
			break;
		}
	      } else if(orbiting == 0) { // now in deep space
		switch(race) {
		case RACE_EMP:
			if(me.mission==EXPLORE&&waypoint_eta(&me)>1)
				me.mission = SPECIAL;//dark sense
			break;
		case RACE_BOR:
			if(me.damage && me.eleS>=10)
				me.mission = SPECIAL;//repair in space
			break;
		default:
			if(me.mission == EXPLORE)
				me.mission = SENSOR_SWEEP;
			if(me.mission == SENSOR_SWEEP) {
			  if(waypoint_eta(&me)<=1) me.mission = EXPLORE;
			}
			break;
		}
	      } else { //orbiting neutral planet
			if(me.mission == SENSOR_SWEEP) {
			  if(waypoint_eta(&me)<=1) me.mission = EXPLORE;
			}
	      }
	      if(has_glory_device(&me)) {
		//if have stupid weapons pop me
		if(is_ship_obsolete(&me)||me.damage) {
		  if(orbiting) {
		    LPlanet( &plan, orbiting );

		    if(rBase[orbiting-1]) {
		      //dont pop me here you fool!
		      if(random(100)>=30) {
			me.fCode[0]='a'+random(26);
			me.fCode[1]='a'+random(26);
			me.fCode[2]='a'+random(26);
		      } else {
			me.fCode[0]='t';
			me.fCode[1]='r';
			me.fCode[2]='g';
		      }
		    } else {  //no base ok for trigger mode
		      me.fCode[0]='t';
		      me.fCode[1]='r';
		      me.fCode[2]='g';
		    }
		    if(plan.species==5&&plan.native>500) { //amorphouses
			 me.fCode[0]='p';
			 me.fCode[1]='o';
			 me.fCode[2]='p';
			 me.xWay=0;
			 me.yWay=0;
			 me.warp=0;
		    }
		  }

		}//obsolete or damaged
	      }
	      if(is_science_ship(&me)) { //onyx  warms
		if(me.hull==64) {
		  if(race==RACE_CRY&&fig.crysclim) {  //crystals like hot
		    if(plan.climate<100 && random(100)<90) {
		      //leave it here
		      me.xWay=0;
		      me.yWay=0;
		      me.warp=0;
		      if(INFO_CLIP(3)) printf("desert-forming with onyx...\n");
		    }
		  } else {
		    if(plan.climate<50 && random(100)<90) {
		      //leave it here
		      me.xWay=0;
		      me.yWay=0;
		      me.warp=0;
		      if(INFO_CLIP(3)) printf("terraforming with onyx...\n");
		    }
		  }

		} else if(me.hull==3) {  //bohemian  warms
		  if(race==RACE_CRY&&fig.crysclim) {  //crystals like hot
		    if(plan.climate<50 && random(100)<90) {
		      //leave it here
		      me.xWay=0;
		      me.yWay=0;
		      me.warp=0;
		      if(INFO_CLIP(3)) printf("desert-forming with bohemian...\n");
		    }
		  } else {
		    if(plan.climate<50 && random(100)<90) {
		      //leave it here
		      me.xWay=0;
		      me.yWay=0;
		      me.warp=0;
		      if(INFO_CLIP(3)) printf("terraforming with bohemian...\n");
		    }
		  }

		} else if(me.hull==8) {  //eros  cools
		  if(race==RACE_CRY&&fig.crysclim) {  //crystals like hot
		    //dont want it here i like hot climates
		    if(INFO_CLIP(3)) printf("scrapping eros\n");
		    me.mission=COLONIZE;
		  } else {
		    if(plan.climate>50 && random(100)<90) {
		      //leave it here
		      me.xWay=0;
		      me.yWay=0;
		      me.warp=0;
		      if(INFO_CLIP(3)) printf("terraforming with eros...\n");
		    }
		  }

		} else {
		  printf("unknown science ship ID %d\n",me.ID);
		}

	      }

	    }

	    //now consider cloaking ships
	    if(can_cloak(&me)) { //uncloak at waypoints only
	      if(waypoint_eta(&me)>1||am_i_lizard_cruiser(&me)) {
		if(random(15)!=0) {
		  me.mission = CLOAK;//CLOAK;;
		  if(CLIP_INFO(3)) printf("Ship %d cloaking...\n",I);
		  me.tow=0;
		  me.iTarget=0;
		}
	      }
	    }

	    //was mission changed?
	    if(me.mission!=original_mission) {
	      if(CLIP_INFO(4)) {
		printf("switching class %d ship %d mission from %d to %d\n",
		classlist[me.hull-1],I,original_mission,me.mission);
	      }
	    }

	    if(ship_needs_renaming(&me)) rename_ship(&me);

	    if(cheat_with_colonies) {
		if(am_i_battlestar(&me)) {
		  if(in_a_minefield[me.ID-1]==0||wmine[in_a_minefield[me.ID-1]-1]==0) {
		     if(me.eleN < 1000) me.eleN += 100; //add free fuel
		     if(CargoR(&me)>=10 && me.torp<100 && me.bays) {
			me.torp += random(4); //free fighters
		     }
		  }//only way to stop battlestar is to web mine it
		}
	    }
	    if(cheat_with_borg) {
		if(am_i_borg_cube(&me)&&me.eleN) {
		  if(me.eleT + me.eleD + me.eleM) {
		    beam_minerals_home(&me);
		    if(CargoR(&me)>=10 && me.torp<100 && me.tbanks) {
			me.torp += random(6); //free torps
		    }
		  }
		}
	    }

	    assert(me.ID==I);
	    SShip( &me, I );
	 } //If
      } //NEXT I
}
